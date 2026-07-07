"""Search for the Explorer tab: name filtering, Find in Files, in-file find.

Three search surfaces, all read-only: the pure helpers here walk the work
tree or scan text with plain Python (never through ``GitService``, never
writing anything), ``FindInFilesModal`` is the project-wide text search
with match-case and file-extension filters, and ``EditorSearchBar`` is the
in-file find bar (``ctrl+f``) that ``EditorPanel`` docks above its editor.
The tree's name filter lives on ``ExplorerView``/``WorkTree`` and uses
``match_file_names`` from here.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Checkbox, Input, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.widgets.text_area import Selection
from textual.worker import get_current_worker

from grove.widgets.footer import GroveFooter

SEARCH_DEBOUNCE = 0.4  # seconds after the last keystroke, like the log search
# shared with the editor's open cap: search skips what the editor couldn't open
MAX_FILE_BYTES = 1_000_000
FIND_LIMIT = 500     # Find in Files stops after this many matching lines
FILTER_LIMIT = 2000  # the tree's name filter stops after this many files


# ---- pure helpers (no widgets) --------------------------------------------------------


def parse_extensions(raw: str) -> frozenset[str] | None:
    """Parse the extension filter: ``py, md`` / ``.ts`` / ``*.rs`` all mean
    the same bare suffixes; empty means no filter (every text file)."""
    parts = (part.strip().lstrip("*").lstrip(".").lower()
             for part in re.split(r"[,\s]+", raw))
    extensions = frozenset(part for part in parts if part)
    return extensions or None


def find_in_text(text: str, query: str, *, case_sensitive: bool) -> list[tuple[int, int, int]]:
    """Every occurrence of *query* in *text* as ``(row, start, end)`` — rows
    and columns 0-based, matching TextArea locations. Literal matching only;
    case-insensitivity goes through the regex engine so column offsets stay
    exact for characters whose lowercase form changes length."""
    if not query:
        return []
    pattern = re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
    matches: list[tuple[int, int, int]] = []
    for row, line in enumerate(text.split("\n")):
        for found in pattern.finditer(line.rstrip("\r")):
            matches.append((row, found.start(), found.end()))
    return matches


@dataclass(frozen=True)
class SearchHit:
    """One matching line from Find in Files."""

    path: Path
    line: int  # 1-based, as shown to the user
    text: str  # the line's content, newline stripped
    spans: tuple[tuple[int, int], ...]  # every occurrence on the line, 0-based cols


def _walk_files(root: Path) -> Iterator[Path]:
    """Every file under *root* in a stable order, skipping ``.git``."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name != ".git")
        for name in sorted(filenames):
            yield Path(dirpath, name)


def match_file_names(
    root: Path,
    pattern: str,
    *,
    limit: int = FILTER_LIMIT,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> tuple[set[Path], set[Path], bool]:
    """Files under *root* whose name contains *pattern* (case-insensitive),
    plus every ancestor directory needed to reach them — the membership sets
    ``WorkTree.filter_paths`` shows while the name filter is active. Returns
    ``(files, dirs, truncated)``."""
    needle = pattern.casefold()
    files: set[Path] = set()
    dirs: set[Path] = set()
    truncated = False
    for path in _walk_files(root):
        if is_cancelled():
            break
        if needle not in path.name.casefold():
            continue
        if len(files) >= limit:
            truncated = True
            break
        files.add(path)
        parent = path.parent
        while parent != root and parent not in dirs:
            dirs.add(parent)
            parent = parent.parent
    return files, dirs, truncated


def search_files(
    root: Path,
    query: str,
    *,
    case_sensitive: bool,
    extensions: frozenset[str] | None,
    limit: int = FIND_LIMIT,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> tuple[list[SearchHit], bool]:
    """Find *query* in the files under *root* — one ``SearchHit`` per
    matching line, with every occurrence's span. Skips ``.git``, files not
    in *extensions* (None = all), and whatever the editor couldn't open
    either (binary, non-UTF-8, oversized). Returns ``(hits, truncated)``."""
    pattern = re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
    hits: list[SearchHit] = []
    truncated = False
    for path in _walk_files(root):
        if truncated or is_cancelled():
            break
        if extensions is not None and path.suffix.lower().lstrip(".") not in extensions:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # binary, non-UTF-8, or unreadable — not searchable text
        if pattern.search(text) is None:
            continue
        for row, line in enumerate(text.split("\n")):
            line = line.rstrip("\r")
            spans = tuple((found.start(), found.end()) for found in pattern.finditer(line))
            if not spans:
                continue
            if len(hits) >= limit:
                truncated = True
                break
            hits.append(SearchHit(path=path, line=row + 1, text=line, spans=spans))
    return hits, truncated


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


# ---- Find in Files ---------------------------------------------------------------------


class FindInFilesModal(ModalScreen[SearchHit | None]):
    """Project-wide text search — dismisses with the chosen ``SearchHit``,
    or None on cancel.

    Searches as you type (debounced, in a thread worker so a big work tree
    never blocks the UI) with a match-case toggle and a file-extension
    filter. ``up``/``down`` move through the results even while the query
    input keeps focus, and ``enter`` opens the selected match — the caller
    turns the hit into an editor subtab positioned on the occurrence.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "open_hit", "Open", priority=True,
                tooltip="Open the selected match in the editor, at its line"),
        Binding("down", "next_hit", "Next", show=False,
                tooltip="Select the next match in the results list"),
        Binding("up", "prev_hit", "Prev", show=False,
                tooltip="Select the previous match in the results list"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without opening anything"),
    ]

    DEFAULT_CSS = """
    FindInFilesModal {
        align: center middle;
        background: $background 60%;
    }
    #find-files-modal {
        width: 90%;
        max-width: 120;
        height: 80%;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #find-query, #find-ext {
        background: $boost;
    }
    #find-filters {
        height: 3;
        margin-top: 1;
    }
    #find-filters Checkbox {
        /* bordered like the extension Input beside it — no offset needed */
        width: auto;
        margin-right: 2;
    }
    #find-ext {
        width: 1fr;
    }
    #find-count {
        height: 1;
        color: $text-muted;
        padding: 0 1;
    }
    #find-results {
        height: 1fr;
        background: $surface;
    }
    """

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self._hits: list[SearchHit] = []
        self._timer: Timer | None = None

    def compose(self):
        with Vertical(id="find-files-modal"):
            yield Input(
                placeholder="Text to find — searches as you type",
                id="find-query",
                tooltip="The text to search for across the project's files — "
                "results update as you type; enter opens the selected match, "
                "esc closes",
            )
            with Horizontal(id="find-filters"):
                yield Checkbox(
                    "Match case", id="find-case",
                    tooltip="Match letter case exactly — off finds the text "
                    "regardless of case",
                )
                yield Input(
                    placeholder="Extensions: py, md — empty = all files",
                    id="find-ext",
                    tooltip="Limit the search to these file extensions, "
                    "separated by commas or spaces (e.g. py, md) — empty "
                    "searches every text file",
                )
            yield Static("", id="find-count")
            results = OptionList(id="find-results")
            results.tooltip = (
                "The matching lines, occurrences highlighted — up/down "
                "selects (also while typing above), enter or a click opens "
                "the match in the editor"
            )
            yield results
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#find-files-modal", Vertical).border_title = "Find in Files"
        self.query_one("#find-query", Input).focus()

    # ---- searching -----------------------------------------------------------------

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.set_timer(SEARCH_DEBOUNCE, self._kick_search)

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        event.stop()
        self._kick_search()

    def _kick_search(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        query = self.query_one("#find-query", Input).value
        if not query:
            self.workers.cancel_group(self, "find-files")
            self._show_results([], truncated=False, searched=False)
            return
        self.query_one("#find-count", Static).update("Searching…")
        self._search(
            query,
            self.query_one("#find-case", Checkbox).value,
            parse_extensions(self.query_one("#find-ext", Input).value),
        )

    @work(exclusive=True, thread=True, group="find-files")
    def _search(self, query: str, case_sensitive: bool,
                extensions: frozenset[str] | None) -> None:
        worker = get_current_worker()
        hits, truncated = search_files(
            self.root, query,
            case_sensitive=case_sensitive,
            extensions=extensions,
            is_cancelled=lambda: worker.is_cancelled,
        )
        if not worker.is_cancelled:  # superseded by a newer query — stay quiet
            self.app.call_from_thread(self._show_results, hits, truncated)

    def _show_results(self, hits: list[SearchHit], truncated: bool,
                      searched: bool = True) -> None:
        self._hits = hits
        results = self.query_one("#find-results", OptionList)
        results.clear_options()
        results.add_options([Option(self._render_hit(hit)) for hit in hits])
        if hits:
            results.highlighted = 0
        if not searched:
            label = ""
        elif not hits:
            label = "No matches"
        else:
            files = len({hit.path for hit in hits})
            label = f"{_count(len(hits), 'matching line')} in {_count(files, 'file')}"
            if truncated:
                label += f" — stopped at the first {FIND_LIMIT}"
        self.query_one("#find-count", Static).update(label)

    def _render_hit(self, hit: SearchHit) -> Text:
        try:
            rel = hit.path.relative_to(self.root)
        except ValueError:
            rel = hit.path
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(f"{rel}:{hit.line}: ", "dim")
        # drop the leading indentation from the preview, shifting the
        # highlight spans along with it
        offset = len(hit.text) - len(hit.text.lstrip())
        line = hit.text.strip()
        base = len(text)
        text.append(line)
        for start, end in hit.spans:
            text.stylize("bold reverse",
                         base + max(start - offset, 0),
                         base + min(end - offset, len(line)))
        return text

    # ---- choosing a hit --------------------------------------------------------------

    def action_open_hit(self) -> None:
        if not self._hits:
            return
        index = self.query_one("#find-results", OptionList).highlighted
        if index is None:
            index = 0
        if 0 <= index < len(self._hits):
            self.dismiss(self._hits[index])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if 0 <= event.option_index < len(self._hits):
            self.dismiss(self._hits[event.option_index])

    def action_next_hit(self) -> None:
        self.query_one("#find-results", OptionList).action_cursor_down()

    def action_prev_hit(self) -> None:
        self.query_one("#find-results", OptionList).action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)


# ---- in-file find bar ------------------------------------------------------------------


class _FindNavControls(Static):
    """Mouse controls for the find bar — the unqualified link actions resolve
    against this widget itself (the quit-corner pattern) and walk up to the
    bar."""

    def __init__(self) -> None:
        super().__init__(
            "[@click=prev]▲ prev[/]  [@click=next]▼ next[/]  [@click=close]✕[/]",
            id="editor-search-nav",
        )
        self.tooltip = (
            "Jump to the previous or next match, wrapping around; "
            "✕ closes the find bar"
        )

    def action_prev(self) -> None:
        self.query_ancestor(EditorSearchBar).action_prev_match()

    def action_next(self) -> None:
        self.query_ancestor(EditorSearchBar).action_next_match()

    def action_close(self) -> None:
        self.query_ancestor(EditorSearchBar).action_close()


class _FindInput(Input):
    """The find bar's query input. Its own arrow bindings replace Input's
    hidden scroll bindings (which only fall through by raising SkipAction),
    so ``↑``/``↓`` both fire deterministically and show in the footer as
    Prev/Next — the display slot for a key belongs to the focused widget's
    binding."""

    BINDINGS = [
        Binding("down", "next_match", "Next", show=False,
                tooltip="Jump to the next match, wrapping around at the end"),
        Binding("up", "prev_match", "Prev",
                tooltip="Jump to the previous match, wrapping around at the start"),
    ]

    def action_next_match(self) -> None:
        self.query_ancestor(EditorSearchBar).action_next_match()

    def action_prev_match(self) -> None:
        self.query_ancestor(EditorSearchBar).action_prev_match()


class EditorSearchBar(Horizontal):
    """The in-file find bar (``ctrl+f``), docked above the editor.

    The current match is simply the TextArea's selection, and matching is
    recomputed from the live buffer on every action, so edits can never
    leave stale results. Matches select as you type; ``enter``/``down``
    jump to the next occurrence and ``up`` to the previous, wrapping
    around, with a ``3/17`` counter. ``escape`` closes the bar — that key
    is ``EditorPanel``'s own priority leave binding (a deeper binding
    could never win it, see the priority-resolves-App-down gotcha), whose
    action closes a still-open bar before ever leaving to the tree — and
    the panel returns focus to the editor via the ``Closed`` message.
    """

    BINDINGS = [
        # priority: the focused Input's own hidden enter binding would
        # otherwise win the key (the input-modal pattern)
        Binding("enter", "next_match", "Next", priority=True,
                tooltip="Jump to the next match, wrapping around at the end"),
        # for when focus sits on the case checkbox; the query input carries
        # its own copies (see _FindInput)
        Binding("down", "next_match", "Next", show=False,
                tooltip="Jump to the next match, wrapping around at the end"),
        Binding("up", "prev_match", "Prev",
                tooltip="Jump to the previous match, wrapping around at the start"),
    ]

    DEFAULT_CSS = """
    EditorSearchBar {
        dock: top;
        height: 3;
        background: $surface;
    }
    EditorSearchBar Input {
        width: 1fr;
        background: $boost;
    }
    EditorSearchBar Checkbox {
        /* bordered like the Input, so it fills the bar's height as-is */
        width: auto;
    }
    #editor-search-count {
        width: auto;
        min-width: 8;
        height: 100%;
        padding: 0 1;
        color: $text-muted;
        content-align: center middle;
    }
    #editor-search-nav {
        width: auto;
        height: 100%;
        padding-right: 1;
        color: $text-muted;
        content-align: center middle;
    }
    #editor-search-nav:hover {
        color: $text;
    }
    """

    class Closed(Message):
        """The bar was closed — the panel restores focus to the editor."""

    def __init__(self) -> None:
        super().__init__()
        self.display = False
        self._editor: TextArea | None = None

    def compose(self):
        yield _FindInput(
            placeholder="Find in file",
            id="editor-search-input",
            tooltip="The text to find in this file — matches select as you "
            "type; enter or ↓ jumps to the next match, ↑ to the previous, "
            "esc closes",
        )
        yield Checkbox(
            "Match case", id="editor-search-case",
            tooltip="Match letter case exactly — off finds the text "
            "regardless of case",
        )
        yield Static("", id="editor-search-count")
        yield _FindNavControls()

    def attach(self, editor: TextArea) -> None:
        """The sibling TextArea this bar searches."""
        self._editor = editor

    def open_bar(self, prefill: str | None = None) -> None:
        """Show the bar and focus its input, optionally prefilled (from the
        editor's selection); a kept query from last time still works."""
        self.display = True
        field = self.query_one("#editor-search-input", Input)
        if prefill:
            field.value = prefill
        field.focus()
        self._find(0)

    def close(self) -> None:
        if not self.display:
            return
        self.display = False
        self.post_message(self.Closed())

    def action_close(self) -> None:
        self.close()

    # ---- matching --------------------------------------------------------------------

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()  # ExplorerView's tree-filter handler must not see this
        self._find(0)

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        event.stop()
        self._find(0)

    def action_next_match(self) -> None:
        self._find(1)

    def action_prev_match(self) -> None:
        self._find(-1)

    def _find(self, step: int) -> None:
        """Select a match: *step* +1 for the next after the cursor, -1 for
        the previous before it, 0 for the first at-or-after it (as-you-type,
        so extending the query stays put on the current match)."""
        editor = self._editor
        counter = self.query_one("#editor-search-count", Static)
        query = self.query_one("#editor-search-input", Input).value
        if editor is None or not query:
            counter.update("")
            return
        case_sensitive = self.query_one("#editor-search-case", Checkbox).value
        matches = find_in_text(editor.text, query, case_sensitive=case_sensitive)
        if not matches:
            counter.update("no matches")
            return
        anchor = min(editor.selection.start, editor.selection.end)
        if step > 0:
            chosen = next((m for m in matches if (m[0], m[1]) > anchor), matches[0])
        elif step < 0:
            chosen = next(
                (m for m in reversed(matches) if (m[0], m[1]) < anchor), matches[-1]
            )
        else:
            chosen = next((m for m in matches if (m[0], m[1]) >= anchor), matches[0])
        row, start, end = chosen
        editor.selection = Selection((row, start), (row, end))
        editor.scroll_cursor_visible(center=True)
        counter.update(f"{matches.index(chosen) + 1}/{len(matches)}")
