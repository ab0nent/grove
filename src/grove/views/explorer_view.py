"""Explorer tab: the project work tree | open files in editor subtabs.

This is Grove's one general write surface outside the sanctioned git
mutations, and it sits outside the read-only story the same way the
Terminal tab does: what happens here is the user's own edit. Grove never
generates or alters file content itself — a save writes back exactly the
bytes the user typed, file operations (new / rename / delete) run on the
user's explicit prompt or confirmation, and none of it goes through
``GitService``. The results are ordinary working-tree changes that show up
in Local Changes through the auto-refresh poll, where they can be
reviewed, committed, or rolled back like any other local change.

Each open file lives in its own subtab on the editor side, like the IDE's
editor tabs (and like the Terminal tab's sessions). A single click in
the tree only moves the cursor — there is no preview; ``enter`` on a
file or a *double* click opens it in its own subtab (an already-open
file just activates its subtab, never a duplicate) and steps into the
editor. While editing, printable keys type into the file (so the app
tab/quit keys are simply characters). Edits save themselves a moment
after typing stops, and any pending save is flushed when leaving the
editor (``escape``), closing a subtab, renaming, or quitting — closing a
subtab can therefore never lose anything, which is why it needs no
confirmation. ``ctrl+s`` still saves immediately, but only out of muscle
memory: auto-save makes it redundant, so it stays off the footer (a
hidden binding). ``ctrl+b`` toggles per-line git blame annotations beside
the code (date, author, commit — the diff panels' ``a``, and JetBrains'
Annotate); the blame itself is an ordinary read-only ``GitService.blame``
of the saved file, refreshed after every save so it tracks the buffer.
``ctrl+r`` cycles a markdown
file's view between the text editor, editor and rendered preview side by
side, and preview alone — the IDE's markdown editor layout control; the
rendered preview follows the buffer (refreshed on each auto-save), and
its links work: web links open in the browser, links to files in the
repository open in their own subtab, anchors scroll the preview.
``ctrl+f`` opens an in-file
find bar (match case toggle, next/previous with a counter, wrapping).
``ctrl+w`` closes the subtab from inside the editor;
from the subtab strip, ``x`` closes
the selected subtab, ``shift+x`` closes all, and ``enter`` steps into the
editor — the ✕ controls above the strip do the same with the mouse. On
the tree, ``n`` creates a file and ``d`` a folder (the name prompt is the
confirmation), ``m`` renames the selected file or directory (prefilled
prompt), and ``x`` deletes the selected file — or empty directory —
behind a ``ConfirmModal``. ``/`` focuses a name filter above the tree
that narrows it to matching files (expanding to show them), and ``f``
opens Find in Files — project-wide text search with match-case and
file-extension filters whose chosen hit opens in an editor subtab at its
line; both searches are plain read-only walks (``explorer_search.py``),
never through ``GitService``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Iterable

from rich.segment import Segment
from rich.style import Style
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.css.query import NoMatches
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import (
    DirectoryTree,
    Input,
    Markdown,
    Static,
    TabbedContent,
    TabPane,
    Tabs,
    TextArea,
    Tree,
)
from textual.widgets._tabbed_content import ContentTab
from textual.widgets.text_area import LanguageDoesNotExist, Selection
from textual.worker import get_current_worker

from grove.git.models import BlameLine
from grove.git.service import GitError
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.diff_render import (
    blame_annotation_width,
    blame_author_width,
    blame_cell,
)
from grove.widgets.explorer_search import (
    FILTER_LIMIT,
    MAX_FILE_BYTES,
    SEARCH_DEBOUNCE,
    EditorSearchBar,
    FindInFilesModal,
    SearchHit,
    match_file_names,
)
from grove.widgets.file_icons import file_icon, folder_icons
from grove.widgets.footer import GroveFooter

EMPTY_STYLE = Style()

# TextArea language per file suffix — only ever applied when the language is
# actually available (the textual[syntax] extra), so a lean install just
# degrades to plain text
_LANGUAGES = {
    ".py": "python",
    ".pyi": "python",
    ".md": "markdown",
    ".markdown": "markdown",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".sql": "sql",
    ".java": "java",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".xml": "xml",
    ".svg": "xml",
}

# refuse to open files past this size — a TUI editor is for source files,
# and a runaway buffer would freeze the whole app (Find in Files shares the
# cap, so it never surfaces a hit the editor would then refuse)
_MAX_FILE_BYTES = MAX_FILE_BYTES


def _dir_has_content(path: Path) -> bool:
    """Whether a directory has any entries at all. An unreadable directory
    counts as non-empty (contents unknown), so only a provably empty folder
    ever gets the tree's ``(empty)`` marker."""
    try:
        return next(path.iterdir(), None) is not None
    except OSError:
        return True


class FileNameModal(ModalScreen[str | None]):
    """Prompt for a file name — dismisses with it, or None on cancel.

    The name is required: confirming with an empty input does nothing.
    Like the branch and session name modals, the prompt itself is the
    confirmation for the operation it drives.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True,
                tooltip="Confirm the file name"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without touching any file"),
    ]

    DEFAULT_CSS = """
    FileNameModal {
        align: center middle;
        background: $background 60%;
    }
    #file-name-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #file-name-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "File name",
                 placeholder: str = "File name") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title
        self.placeholder = placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="file-name-modal"):
            yield Static(self.summary)
            yield Input(
                value=self.initial, placeholder=self.placeholder,
                tooltip="The name, optionally with subdirectories — "
                "enter confirms, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#file-name-modal", Vertical).border_title = self.title_text
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_confirm()

    def action_confirm(self) -> None:
        name = self.query_one(Input).value.strip()
        if name:
            self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)


class WorkTree(DirectoryTree):
    """The repository work tree, minus the ``.git`` directory itself.

    Carries the file-management keys; the operations themselves live on
    ``ExplorerView``, which owns the modals and the editor fix-ups.
    """

    BINDINGS = [
        Binding("n", "new_file", "New file",
                tooltip="Create a new file in the selected directory "
                "(subdirectories in the name are created as needed)"),
        Binding("d", "new_folder", "New folder",
                tooltip="Create a new folder in the selected directory "
                "(nested folders in the name are created as needed)"),
        Binding("m", "rename_entry", "Rename",
                tooltip="Rename the selected file or directory"),
        Binding("x", "delete_entry", "Delete",
                tooltip="Delete the selected file or empty directory from disk "
                "(asks to confirm)"),
        Binding("slash", "filter_tree", "Filter",
                tooltip="Filter the tree to files whose name contains the "
                "typed text (case-insensitive) — esc in the filter clears it"),
        Binding("f", "find_in_files", "Find in files",
                tooltip="Search for text across the project's files, with "
                "match-case and file-extension filters — the chosen match "
                "opens in the editor at its line"),
    ]

    # the click chain behind the next selection event (0 keyboard, 1 single
    # click, 2+ double click) — Tree's messages don't say, and each click of
    # a double click produces its own FileSelected
    _click_chain = 0

    # what the name filter left visible (files to show, directories leading
    # to them) — None while no filter is active. Built by ExplorerView's
    # filter worker from a walk of the work tree, so filter_paths stays a
    # cheap membership test however often directory loads call it.
    _name_filter: tuple[set[Path], set[Path]] | None = None

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        entries = [path for path in paths if path.name != ".git"]
        if self._name_filter is None:
            return entries
        files, dirs = self._name_filter
        return [path for path in entries
                if (path in dirs if path.is_dir() else path in files)]

    def set_name_filter(self, sets: tuple[set[Path], set[Path]] | None) -> None:
        self._name_filter = sets

    @property
    def filter_active(self) -> bool:
        return self._name_filter is not None

    @work(exclusive=True, group="tree-filter-expand")
    async def expand_matches(self) -> None:
        """Expand every directory the name filter left visible — each one
        leads to a match, so the filtered tree shows its results at once.
        Bounded, and bails out if the filter is cleared mid-walk."""
        expanded = 0
        queue = [self.root]
        while queue and expanded < 400 and self._name_filter is not None:
            node = queue.pop(0)
            if node.data is None or not node.allow_expand:
                continue
            try:
                # same guard as reveal: an auto-refresh reload can orphan the
                # load queue mid-walk — bail out rather than hang
                async with asyncio.timeout(2.0):
                    await self._add_to_load_queue(node)
            except TimeoutError:
                return
            node.expand()
            expanded += 1
            queue.extend(node.children)

    def render_label(self, node, base_style, style):
        # per-file-type icons (file_icons.py): emoji by default, Nerd Font
        # glyphs with colors behind the config flag. The base renderer reads
        # the ICON_* class attributes off self, so setting them as instance
        # attributes just before delegating swaps the icon for exactly this
        # node while keeping all of the base label styling.
        entry = node.data
        color: str | None = None
        empty = False
        if entry is not None:
            nerd = self.app.config.nerd_font_icons
            if node.allow_expand:
                empty = not _dir_has_content(entry.path)
                self.ICON_NODE, self.ICON_NODE_EXPANDED = folder_icons(nerd=nerd, empty=empty)
            else:
                self.ICON_FILE, color = file_icon(entry.path.name, nerd=nerd)
        text = super().render_label(node, base_style, style)
        if color is not None and self.is_mounted:  # unmounted: no icon prefix yet
            text.stylize(color, 0, len(self.ICON_FILE.rstrip()))
        if empty:
            # a collapsed folder gives no other clue whether expanding it
            # would show anything (Nerd Font mode also outlines the icon)
            text.append(" (empty)", "dim")
        return text

    def _on_click(self, event) -> None:
        # runs alongside Tree's own _on_click (every MRO handler is
        # dispatched), which does the actual selecting — this only remembers
        # how the coming FileSelected was produced
        self._click_chain = event.chain

    def consume_click(self) -> int:
        """The click chain behind the next selection event: 0 for keyboard,
        1 for a single click, 2+ for a double click."""
        chain, self._click_chain = self._click_chain, 0
        return chain

    @property
    def cursor_path(self) -> Path | None:
        node = self.cursor_node
        return None if node is None or node.data is None else node.data.path

    def action_new_file(self) -> None:
        self.query_ancestor(ExplorerView).new_file(self.cursor_path)

    def action_new_folder(self) -> None:
        self.query_ancestor(ExplorerView).new_folder(self.cursor_path)

    def action_rename_entry(self) -> None:
        self.query_ancestor(ExplorerView).rename_entry(self.cursor_path)

    def action_delete_entry(self) -> None:
        self.query_ancestor(ExplorerView).delete_entry(self.cursor_path)

    def action_filter_tree(self) -> None:
        self.query_ancestor(ExplorerView).focus_filter()

    def action_find_in_files(self) -> None:
        self.query_ancestor(ExplorerView).find_in_files()

    @work
    async def reveal(self, path: Path) -> None:
        """Expand the tree down to *path*, move the cursor onto it, and focus
        the tree — the locate control. Directory contents load lazily on a
        queue, so each level is awaited before its child can be looked up."""
        try:
            parts = path.resolve().relative_to(Path(self.path).resolve()).parts
        except ValueError:
            return  # not under the work tree
        node = self.root
        for part in parts:
            if node.data is None or not node.allow_expand:
                return
            try:
                # the timeout covers an auto-refresh reload orphaning the
                # load queue mid-reveal — bail out rather than hang
                async with asyncio.timeout(2.0):
                    await self._add_to_load_queue(node)
            except TimeoutError:
                return
            node.expand()
            child = next(
                (c for c in node.children
                 if c.data is not None and c.data.path.name == part),
                None,
            )
            if child is None:
                return  # gone from disk (deleted or renamed outside)
            node = child
        self.move_cursor(node)
        self.focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("rename_entry", "delete_entry"):
            path = self.cursor_path
            # the repo root itself can't be renamed or deleted
            if path is None or path == Path(self.path):
                return None
        return True

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        # the m/x gate above follows the cursor, but check_action results are
        # only re-evaluated on an explicit refresh — without this the footer
        # keeps the key set computed at focus time (e.g. rename/delete stay
        # hidden after moving off the root, or visible after moving onto it)
        self.screen.refresh_bindings()


class _EditorTab(ContentTab):
    """A subtab whose label's ✕ closes it without activating it first.

    A click on any tab normally posts ``Tab.Clicked`` (activation) *before*
    the label's link action runs — Textual dispatches every MRO class's
    ``_on_click``, most-derived first — so a plain ``@click`` ✕ would flash
    a background tab active and, worse, race the removal: ``Tabs`` crashes
    activating a tab the close already removed. This handler runs first, and
    for a click on the ✕ (recognized by the label link's ``@click`` style
    meta) it swallows the event — ``prevent_default`` stops the dispatch walk
    before ``Tab`` and ``Widget`` ever see it — and runs the close action
    itself. Clicks anywhere else on the label fall through untouched.

    ``TabbedContent.add_pane`` hard-codes plain ``ContentTab`` with no
    factory to override, so ``_add_editor`` swaps the fresh tab's
    ``__class__`` to this one (same instance layout — no added state)."""

    async def _on_click(self, event: events.Click) -> None:
        action = event.style.meta.get("@click")
        if action:
            event.prevent_default()
            event.stop()
            await self.app.run_action(action, default_namespace=self)


class _TabControls(Static):
    """The mouse controls for the editor subtabs — sits over the right end
    of the subtab strip. The unqualified link actions resolve against this
    widget itself (same pattern as the summary cards' ✕ and the quit corner),
    so the handlers live here and walk up to the view."""

    def __init__(self) -> None:
        super().__init__(
            "[@click=locate]⌖ locate[/]  "
            "[@click=close_tab]✕ close[/]  [@click=close_all]✕✕ close all[/] ",
            id="editor-tab-controls",
        )
        self.tooltip = (
            "Locate selects the active file in the project tree; close "
            "closes the active editor tab, or all of them — any pending "
            "edit is saved first, so nothing is lost"
        )

    def action_locate(self) -> None:
        self.query_ancestor(ExplorerView).locate_active()

    def action_close_tab(self) -> None:
        self.query_ancestor(ExplorerView).close_active()

    def action_close_all(self) -> None:
        self.query_ancestor(ExplorerView).close_all()


class BlameGutter(Widget):
    """Per-line git blame beside the editor — JetBrains "Annotate".

    Renders one annotation cell (date, author, sha) per visible document
    line, in the same format as the diff panels' blame gutter, kept in step
    with the editor's vertical scroll. The blame data comes from the
    read-only ``GitService.blame`` of the file *on disk*, which the panel
    saves before every (re)load, so line numbers always match the buffer.
    Hidden entirely while annotations are off.
    """

    DEFAULT_CSS = """
    BlameGutter {
        width: auto;
        height: 1fr;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self.display = False
        self._blame: dict[int, BlameLine] | None = None
        self._suppressed = False
        self._author_width = 0
        self._editor: TextArea | None = None

    def attach(self, editor: TextArea) -> None:
        """The sibling TextArea whose scroll position drives the gutter."""
        self._editor = editor

    def set_blame(self, blame: dict[int, BlameLine] | None) -> None:
        self._blame = blame
        if blame is not None:
            self._author_width = blame_author_width(blame)
            self.styles.width = blame_annotation_width(self._author_width)
        self._sync_display()
        self.refresh()

    def set_suppressed(self, suppressed: bool) -> None:
        """Hide the gutter regardless of blame state — preview-only view
        mode shows no editor lines for the annotations to align with."""
        self._suppressed = suppressed
        self._sync_display()

    def _sync_display(self) -> None:
        self.display = self._blame is not None and not self._suppressed

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        if self._blame is None or self._editor is None:
            return Strip.blank(width, EMPTY_STYLE)
        line_number = round(self._editor.scroll_y) + y + 1  # blame is 1-based
        text = blame_cell(self._blame.get(line_number), self._author_width)
        segments = [
            Segment(segment.text, segment.style or EMPTY_STYLE, segment.control)
            for segment in text.render(self.app.console)
        ]
        return Strip(segments).adjust_cell_length(width, EMPTY_STYLE)


class EditorPanel(Horizontal):
    """One open file: a code ``TextArea`` inside its own subtab, with an
    optional ``BlameGutter`` on its left (``ctrl+b``) and, for markdown
    files, a rendered ``Markdown`` preview on its right (``ctrl+r``).

    Owns the file path, the dirty flag, and the auto-save: an edit schedules
    a save shortly after typing stops, and ``flush`` saves immediately at
    the leave/close/rename/quit boundaries so a buffer is never silently
    dropped.
    """

    AUTOSAVE_DELAY = 1.0  # seconds after the last keystroke

    # markdown view modes, in ctrl+r cycling order — the same three layouts
    # as the IDE's markdown editor control
    VIEW_MODES = ("editor", "split", "preview")

    BINDINGS = [
        # priority: a focused TextArea would otherwise swallow the keys
        # (ctrl+w is TextArea's delete-word-left, which keeps its
        # ctrl+backspace / alt+backspace aliases)
        # hidden: auto-save makes a Save key redundant, but the keystroke is
        # kept as a no-op-when-clean flush for muscle memory
        Binding("ctrl+s", "save", "Save", show=False, priority=True,
                tooltip="Save the file now (edits also save themselves a moment "
                "after you stop typing)"),
        Binding("ctrl+w", "close", "Close tab", priority=True,
                tooltip="Close this file's tab, saving any pending edit first"),
        Binding("ctrl+b", "toggle_annotate", "Annotate", priority=True,
                tooltip="Toggle per-line git blame annotations beside the code "
                "(date, author, commit — JetBrains Annotate)"),
        Binding("ctrl+f", "find", "Find", priority=True,
                tooltip="Find text in this file — enter or ↓ jumps to the next "
                "match, ↑ to the previous, with a match-case toggle; esc "
                "closes the find bar"),
        # markdown files only (see check_action)
        Binding("ctrl+r", "cycle_view", "View", priority=True,
                tooltip="Cycle the markdown view between the text editor, "
                "editor and rendered preview side by side, and preview alone"),
        Binding("escape", "leave", "To tree", priority=True,
                tooltip="Save any pending edit and return focus to the file tree "
                "(the file stays open)"),
    ]

    class DirtyChanged(Message):
        """The buffer's dirty state flipped — the view syncs the tab label."""

        def __init__(self, editor: EditorPanel) -> None:
            self.editor = editor
            super().__init__()

    def __init__(self, path: Path, text: str) -> None:
        super().__init__()
        self.path = path
        self._text = text
        self.dirty = False
        self.annotate = False
        self.view_mode = "editor"
        self._save_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        # the find bar docks above the editor regardless of this panel's
        # horizontal layout; hidden until ctrl+f
        yield EditorSearchBar()
        yield BlameGutter()
        # no tooltip on the TextArea, same as the commit-message editors: a
        # tooltip popping over a large editing surface is intrusive
        yield TextArea(show_line_numbers=True, soft_wrap=False, tab_behavior="indent")
        # the rendered markdown, hidden until a view mode asks for it — always
        # composed (cheap while empty) so a rename onto .md just works. No
        # tooltip, for the same reason as the TextArea: it's a large reading
        # surface the pointer lives on.
        preview = VerticalScroll(Markdown(), classes="editor-preview")
        preview.display = False
        yield preview

    def on_mount(self) -> None:
        editor = self.query_one(TextArea)
        with self.prevent(TextArea.Changed):  # loading is not an edit
            editor.load_text(self._text)
        language = _LANGUAGES.get(self.path.suffix.lower())
        try:
            editor.language = language if language in editor.available_languages else None
        except LanguageDoesNotExist:
            # tree-sitter is importable but this language's package isn't
            # (a partial syntax install) — degrade to plain text, don't crash
            editor.language = None
        gutter = self.query_one(BlameGutter)
        gutter.attach(editor)
        self.query_one(EditorSearchBar).attach(editor)
        # soft wrap is off, so one document line is one visual line and the
        # gutter only has to follow the editor's vertical scroll
        self.watch(editor, "scroll_y", lambda _: gutter.refresh(), init=False)
        self._update_title()

    # ---- save ----------------------------------------------------------------------

    def flush(self) -> bool:
        """Save any pending edit right now; True when the buffer is clean."""
        self._cancel_autosave()
        if not self.dirty:
            return True
        # the document reassembles with its detected newline style, so a CRLF
        # file round-trips unchanged; write bytes to skip any re-translation
        text = self.query_one(TextArea).text
        try:
            self.path.write_bytes(text.encode("utf-8"))
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return False
        self._set_buffer_dirty(False)
        if self.annotate:
            # the save may have moved lines — re-blame the file so the
            # gutter lines up with the buffer again
            self._load_blame()
        if self.view_mode != "editor":
            # the preview rides the auto-save debounce: it re-renders a
            # moment after typing stops, not on every keystroke
            self._refresh_preview()
        return True

    def discard(self) -> None:
        """Forget the pending edit — used when the file itself was deleted,
        where a flush would recreate it."""
        self._cancel_autosave()
        self._set_buffer_dirty(False)

    def action_save(self) -> None:
        self.flush()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        event.stop()
        self._set_buffer_dirty(True)
        # save AUTOSAVE_DELAY after the *last* keystroke, not the first
        self._cancel_autosave()
        self._save_timer = self.set_timer(self.AUTOSAVE_DELAY, self.flush)

    def _cancel_autosave(self) -> None:
        if self._save_timer is not None:
            self._save_timer.stop()
            self._save_timer = None

    def _set_buffer_dirty(self, dirty: bool) -> None:
        if dirty != self.dirty:
            self.dirty = dirty
            self._update_title()
            self.post_message(self.DirtyChanged(self))

    def retarget(self, path: Path) -> None:
        """Follow the open file to its new path after a rename."""
        self.path = path
        if not self.is_markdown and self.view_mode != "editor":
            # renamed away from markdown — nothing to preview anymore
            self._set_view_mode("editor")
        self._update_title()
        if self.annotate:
            self._load_blame()  # blame is keyed to the path

    # ---- annotate (git blame) --------------------------------------------------------

    def action_toggle_annotate(self) -> None:
        """Toggle the blame gutter — like ``a`` on the diff panels, but for
        the whole file being edited."""
        if self.annotate:
            self.annotate = False
            self.query_one(BlameGutter).set_blame(None)
            return
        # blame reads the file on disk, so any pending edit is saved first
        # (annotate is still off here, so the flush can't double-load; a
        # failed save just annotates the last-saved content)
        self.flush()
        self.annotate = True
        self._load_blame()

    @work(exclusive=True, group="editor-blame")
    async def _load_blame(self) -> None:
        try:
            rel = self.path.relative_to(self.app.repo_path)
        except ValueError:
            rel = self.path
        try:
            blame = await self.app.git.blame(str(rel))
        except GitError as error:
            # e.g. an untracked file: git has no history to annotate
            self.annotate = False
            self.query_one(BlameGutter).set_blame(None)
            self.notify(error.stderr.strip() or str(error),
                        severity="error", title="git blame")
            return
        if self.annotate:  # the toggle may have flipped off mid-request
            self.query_one(BlameGutter).set_blame(blame)

    # ---- find in file ----------------------------------------------------------------

    def action_find(self) -> None:
        """Open the in-file find bar, prefilled from a single-line selection
        (a kept query from last time still works otherwise)."""
        editor = self.query_one(TextArea)
        selected = editor.selected_text
        prefill = selected if selected and "\n" not in selected else None
        self.query_one(EditorSearchBar).open_bar(prefill)

    def on_editor_search_bar_closed(self, event: EditorSearchBar.Closed) -> None:
        event.stop()
        self.focus_editor()

    def goto(self, line: int, start: int, end: int) -> None:
        """Select a match — 1-based line, 0-based column span — and scroll
        it into view; out-of-range values are clamped, since the buffer may
        have moved under a search result."""
        editor = self.query_one(TextArea)
        row = max(0, min(line - 1, editor.document.line_count - 1))
        width = len(editor.document.get_line(row))
        editor.selection = Selection((row, min(start, width)), (row, min(end, width)))
        editor.scroll_cursor_visible(center=True)

    # ---- markdown view modes (editor / split / preview) -------------------------------

    @property
    def is_markdown(self) -> bool:
        return _LANGUAGES.get(self.path.suffix.lower()) == "markdown"

    def action_cycle_view(self) -> None:
        """Cycle editor → editor + preview → preview for markdown files —
        the IDE's markdown editor layout control."""
        if not self.is_markdown:
            return
        modes = self.VIEW_MODES
        self._set_view_mode(modes[(modes.index(self.view_mode) + 1) % len(modes)])
        # focus follows the visible surface (the TextArea just hid under
        # preview-only mode, and hidden widgets can't keep focus)
        self.focus_editor()

    def _set_view_mode(self, mode: str) -> None:
        self.view_mode = mode
        self.query_one(TextArea).display = mode != "preview"
        self.query_one(".editor-preview").display = mode != "editor"
        # blame annotations align with editor lines, which preview-only
        # mode doesn't show — and neither has a text surface for the find bar
        self.query_one(BlameGutter).set_suppressed(mode == "preview")
        if mode == "preview":
            self.query_one(EditorSearchBar).close()
        if mode != "editor":
            self._refresh_preview()
        self._update_title()
        # the annotate/view gates in check_action depend on the mode, and
        # gates are only re-evaluated on an explicit refresh
        self.screen.refresh_bindings()

    def _refresh_preview(self) -> None:
        # Markdown.update returns an AwaitComplete that schedules itself —
        # nothing to await here
        self.query_one(Markdown).update(self.query_one(TextArea).text)

    def on_markdown_link_clicked(self, event: Markdown.LinkClicked) -> None:
        """Links in the preview work like the IDE's: web links open in the
        browser, links to repository files open in their own subtab, and
        anchors scroll the preview."""
        event.stop()
        href = event.href
        if href.startswith(("http://", "https://")):
            self.app.open_url(href)
            return
        if href.startswith("#"):
            self.query_one(Markdown).goto_anchor(href[1:])
            return
        target = (self.path.parent / href.split("#", 1)[0]).resolve()
        if target.is_file() and target.is_relative_to(self.app.repo_path):
            self.query_ancestor(ExplorerView).open_path(target)
        else:
            self.notify(f"Can't open link target {href!r}",
                        severity="warning", title="Explorer")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "cycle_view" and not self.is_markdown:
            return None  # nothing to preview — hide the key entirely
        if action in ("toggle_annotate", "find") and self.view_mode == "preview":
            return None  # no editor lines to annotate or search
        return True

    def _update_title(self) -> None:
        try:
            name = self.path.relative_to(self.app.repo_path)
        except ValueError:
            name = self.path
        self.border_title = str(name)
        mode = {"split": "editor + preview", "preview": "preview"}.get(self.view_mode, "")
        dirty = "● modified" if self.dirty else ""
        self.border_subtitle = " · ".join(part for part in (dirty, mode) if part)

    # ---- focus / close ---------------------------------------------------------------

    def action_leave(self) -> None:
        bar = self.query_one(EditorSearchBar)
        if bar.display:
            # this priority binding wins escape even while the find bar has
            # focus (priority resolves App-down — see the gotchas), so the
            # bar's close lives here: the first escape closes it (its Closed
            # handler restores focus to the editor), the next leaves to the
            # tree
            bar.close()
            return
        self.flush()
        # the sibling tree inside the same ExplorerView, like CommitPanel's leave
        self.query_ancestor(ExplorerView).focus_tree()

    def action_close(self) -> None:
        self.query_ancestor(ExplorerView).close_editor(self)

    def focus_editor(self) -> None:
        if self.view_mode == "preview":
            # the TextArea is hidden — the scrollable preview takes its place
            self.query_one(".editor-preview").focus()
        else:
            self.query_one(TextArea).focus()


class ExplorerView(Horizontal):
    BINDINGS = [
        # active only while the subtab strip has focus (see check_action), so
        # they never collide with the tree's x (delete) and n (new file)
        Binding("x", "close_tab", "Close tab",
                tooltip="Close the selected editor tab, saving any pending "
                "edit first"),
        # bound as the capital letter: Textual delivers shift+letter as "X",
        # so a "shift+x" binding would never fire (see gotchas in CLAUDE.md)
        Binding("X", "close_all_tabs", "Close all", key_display="shift+x",
                tooltip="Close all editor tabs, saving any pending edits first"),
        Binding("l", "locate_file", "Locate",
                tooltip="Select the active editor's file in the project tree, "
                "expanding folders as needed"),
        Binding("enter", "focus_editor", "To editor",
                tooltip="Move focus from the editor tab strip into the "
                "selected file's editor"),
    ]

    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        self.repo_path = repo_path
        self._counter = 0        # subtab numbers only go up, so ids never collide
        self._opening: set[Path] = set()  # files mid-mount (guards double-open)
        self._filter_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="explorer-panel"):
            yield Static("Project", id="explorer-title")
            yield Input(
                placeholder="Filter files by name",
                id="tree-filter",
                tooltip="Show only files whose name contains this text "
                "(case-insensitive) — the tree expands to the matches; "
                "esc clears the filter, enter moves into the tree",
            )
            tree = WorkTree(self.repo_path, id="explorer-tree")
            # no tooltip, same as the TextAreas and the terminal: the pointer
            # lives on this surface while browsing, so a tooltip keeps popping
            # over the entries; the footer keys explain the actions instead
            yield tree
        with Vertical(id="editor-side"):
            yield _TabControls()
            placeholder = Static(
                "No file open — double-click one in the tree.", id="editor-placeholder"
            )
            placeholder.tooltip = (
                "The editor is empty — double-click a file in the work tree on "
                "the left (or press enter on it) to open it"
            )
            yield placeholder
            yield TabbedContent(id="editor-tabs")

    def on_mount(self) -> None:
        self._update_placeholder()

    # ---- opening files ---------------------------------------------------------------

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        self.select_path(event.path, click_chain=self.query_one(WorkTree).consume_click())

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        # a directory click must not leak its flag into the next keyboard enter
        self.query_one(WorkTree).consume_click()

    def select_path(self, path: Path, *, click_chain: int = 0) -> None:
        """Tree selection. A single click only moves the tree cursor — no
        preview; keyboard enter or a double click opens the file and steps
        into the editor."""
        if click_chain == 1:
            return
        self.open_path(path)

    def open_path(self, path: Path, *,
                  location: tuple[int, int, int] | None = None) -> None:
        """Open a file in a subtab and step into its editor — an already-open
        file just activates its existing subtab instead of opening twice.
        *location* (a 1-based line with a 0-based column span, from Find in
        Files) selects that occurrence once the editor is up."""
        editor = self._editor_for(path)
        if editor is not None:
            self._activate(editor)
            if location is not None:
                editor.goto(*location)
            return
        if path in self._opening:
            return  # a repeated open racing the first subtab's mount
        text = self._read(path)
        if text is None:
            return
        self._opening.add(path)
        self._add_editor(path, text, location)

    def _read(self, path: Path) -> str | None:
        """Read a file for editing; None (with a notification) for binary,
        non-UTF-8, oversized, or unreadable files."""
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                self.notify(f"{path.name} is too large to edit here (over 1 MB)",
                            severity="warning", title="Explorer")
                return None
            return path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            self.notify(f"{path.name} is not a UTF-8 text file",
                        severity="warning", title="Explorer")
            return None
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return None

    @work
    async def _add_editor(self, path: Path, text: str,
                          location: tuple[int, int, int] | None = None) -> None:
        try:
            self._counter += 1
            pane_id = f"edit-{self._counter}"
            editor = EditorPanel(path, text)
            pane = TabPane(self._tab_label(pane_id, path.name, dirty=False),
                           editor, id=pane_id)
            tabs = self.query_one("#editor-tabs", TabbedContent)
            await tabs.add_pane(pane)
            # give the label's ✕ its close-without-activating behavior —
            # see _EditorTab for why this is a class swap
            tabs.get_tab(pane_id).__class__ = _EditorTab
            self._refresh_tab_label(editor)  # sets the tab's tooltip too
            self._update_placeholder()
            tabs.active = pane.id
            editor.focus_editor()
            if location is not None:
                editor.goto(*location)
        finally:
            self._opening.discard(path)

    def _activate(self, editor: EditorPanel) -> None:
        # stepping into the editor also sidesteps the hidden-pane focus-flip
        # gotcha: focus never lingers in a subtab that just got hidden
        pane = editor.query_ancestor(TabPane)
        if pane is None or not pane.id:
            return
        self.query_one("#editor-tabs", TabbedContent).active = pane.id
        editor.focus_editor()

    # ---- closing subtabs ---------------------------------------------------------------

    def action_close_tab(self) -> None:
        self.close_active()

    def action_close_all_tabs(self) -> None:
        self.close_all()

    def close_active(self) -> None:
        editor = self.active_editor
        if editor is not None:
            self.close_editor(editor)

    def close_editor(self, editor: EditorPanel) -> None:
        if not editor.flush():
            return  # the pending save failed; don't drop the buffer on the floor
        pane = editor.query_ancestor(TabPane)
        if pane is not None and pane.id:
            self._remove_panes([pane.id])

    def close_pane(self, pane_id: str) -> None:
        """Close one subtab by pane id — the ✕ on the subtab's own label,
        routed here through ``GroveApp.action_close_editor_tab``."""
        tabs = self.query_one("#editor-tabs", TabbedContent)
        try:
            editor = tabs.get_pane(pane_id).query_one(EditorPanel)
        except (ValueError, NoMatches):
            return  # already closing (a second click racing the removal)
        if not editor.flush():
            return  # the pending save failed; don't drop the buffer on the floor
        self._remove_panes([pane_id])

    def close_all(self) -> None:
        editors = list(self.query(EditorPanel))
        if not all([editor.flush() for editor in editors]):  # flush every one
            return
        pane_ids = [pane.id for pane in self.query("#editor-tabs TabPane") if pane.id]
        self._remove_panes(pane_ids)

    @work
    async def _remove_panes(self, pane_ids: list[str]) -> None:
        tabs = self.query_one("#editor-tabs", TabbedContent)
        # only pull focus around if it was inside a removed subtab — closing
        # from the strip or the ✕ controls must not yank focus elsewhere
        focused = self.app.focused
        refocus = False
        for pane_id in pane_ids:
            try:
                pane = tabs.get_pane(pane_id)
            except (ValueError, NoMatches):
                continue  # already gone (a delete racing a close)
            if focused is not None and (
                focused is pane or pane in focused.ancestors_with_self
            ):
                refocus = True
            await tabs.remove_pane(pane_id)
        self._update_placeholder()
        if refocus:
            self.focus_pane()

    def _update_placeholder(self) -> None:
        has_tabs = bool(self.query("#editor-tabs TabPane"))
        self.query_one("#editor-placeholder", Static).display = not has_tabs
        self.query_one("#editor-tabs", TabbedContent).display = has_tabs
        self.query_one(_TabControls).display = has_tabs

    # ---- wiring -------------------------------------------------------------------------

    @property
    def active_editor(self) -> EditorPanel | None:
        tabs = self.query_one("#editor-tabs", TabbedContent)
        if not tabs.active:
            return None
        try:
            return tabs.get_pane(tabs.active).query_one(EditorPanel)
        except (ValueError, NoMatches):
            # mid-removal: the strip still names the pane but it's unmounted —
            # the footer's bindings refresh calls check_action in that window
            return None

    def _editor_for(self, path: Path) -> EditorPanel | None:
        for editor in self.query(EditorPanel):
            if editor.path == path:
                return editor
        return None

    def flush_all(self) -> bool:
        """Save every subtab's pending edit; True when all buffers are clean."""
        return all([editor.flush() for editor in self.query(EditorPanel)])

    def on_editor_panel_dirty_changed(self, event: EditorPanel.DirtyChanged) -> None:
        event.stop()
        self._refresh_tab_label(event.editor)

    def _tab_label(self, pane_id: str, name: str, dirty: bool) -> Content:
        """The subtab's label: file name, dirty dot, and the per-tab ✕ close
        control. The ✕ is a link action, and it must be app-qualified: an
        unqualified link action resolves against the widget rendering it —
        here Textual's internal ContentTab, which takes no custom actions —
        so it routes through ``GroveApp.action_close_editor_tab`` instead.
        The name goes in as a template variable, never parsed as markup, so
        a bracket in a file name can't break the label."""
        return Content.from_markup(
            f"$name{' ●' if dirty else ''}"
            f" [dim][@click=app.close_editor_tab({pane_id!r})]✕[/][/]",
            name=name,
        )

    def _refresh_tab_label(self, editor: EditorPanel) -> None:
        pane = editor.query_ancestor(TabPane)
        if pane is None or not pane.id:
            return
        tabs = self.query_one("#editor-tabs", TabbedContent)
        try:
            tab = tabs.get_tab(pane.id)
        except (ValueError, NoMatches):
            return  # the subtab closed while the message was in flight
        tab.label = self._tab_label(pane.id, editor.path.name, editor.dirty)
        tab.tooltip = (
            f"{self._display(editor.path)} — the ✕ closes this tab; a pending "
            "edit is saved first, so nothing is lost"
        )

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # inner subtab activations are this view's business — don't let them
        # bubble to GroveApp's outer-tab handler. Focus is deliberately left
        # alone: arrowing along the strip previews files, and enter (or a
        # click into the editor) moves into one.
        event.stop()

    def action_focus_editor(self) -> None:
        editor = self.active_editor
        if editor is not None:
            editor.focus_editor()

    def action_locate_file(self) -> None:
        self.locate_active()

    def locate_active(self) -> None:
        """Select the active editor's file in the work tree — the ⌖ locate
        control and the strip's l key, like the IDE's Select Opened File."""
        editor = self.active_editor
        if editor is not None:
            self.query_one(WorkTree).reveal(editor.path)

    def refresh_tree(self) -> None:
        """Reload the work tree (expansion is preserved); the open editor
        buffers are deliberately left alone."""
        tree = self.query_one(WorkTree)
        tree.reload()
        if tree.filter_active:
            # a reload collapses lazily-loaded levels — re-show the matches
            tree.expand_matches()

    def focus_tree(self) -> None:
        self.query_one(WorkTree).focus()

    def focus_pane(self) -> None:
        """Focus the active subtab's editor when one is open, else the tree —
        mirrors how the Terminal tab drops straight back into the shell."""
        editor = self.active_editor
        if editor is not None:
            editor.focus_editor()
        else:
            self.focus_tree()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("close_tab", "close_all_tabs", "locate_file", "focus_editor"):
            # these keys belong to the subtab strip: elsewhere x/n mean
            # delete/new-file on the tree, and enter selects a tree node
            focused = self.screen.focused
            if not isinstance(focused, Tabs) or focused not in self.query("Tabs"):
                return None
            return True if self.active_editor is not None else None
        return True

    # ---- search (tree name filter + find in files) -----------------------------------

    def focus_filter(self) -> None:
        self.query_one("#tree-filter", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "tree-filter":
            return  # e.g. a find bar's input, which stops its own events
        event.stop()
        # debounce like the log search: filter after the last keystroke
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(SEARCH_DEBOUNCE, self._kick_filter)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "tree-filter":
            return
        event.stop()
        if self._filter_timer is not None:  # apply a pending edit right away
            self._filter_timer.stop()
            self._kick_filter()
        self.focus_tree()

    def on_key(self, event) -> None:
        # escape in the filter input: clear the filter first, then (or when
        # already empty) return to the tree — the log search's pattern; both
        # claim the key from the app's quit binding
        filter_input = self.query_one("#tree-filter", Input)
        if event.key == "escape" and filter_input.has_focus:
            event.stop()
            event.prevent_default()
            if filter_input.value:
                filter_input.value = ""  # Changed → debounce clears the filter
            else:
                self.focus_tree()

    def _kick_filter(self) -> None:
        self._filter_timer = None
        self._filter_files(self.query_one("#tree-filter", Input).value.strip())

    @work(exclusive=True, thread=True, group="tree-filter")
    def _filter_files(self, pattern: str) -> None:
        """Walk the work tree for name matches off the UI thread — a big
        repository must not stall the app between keystrokes."""
        worker = get_current_worker()
        if pattern:
            files, dirs, truncated = match_file_names(
                self.repo_path, pattern, is_cancelled=lambda: worker.is_cancelled
            )
            result: tuple[set[Path], set[Path]] | None = (files, dirs)
        else:
            result, truncated = None, False
        if not worker.is_cancelled:  # superseded by a newer pattern — stay quiet
            self.app.call_from_thread(self._apply_filter, result, truncated)

    def _apply_filter(self, result: tuple[set[Path], set[Path]] | None,
                      truncated: bool) -> None:
        tree = self.query_one(WorkTree)
        tree.set_name_filter(result)
        title = self.query_one("#explorer-title", Static)
        if result is None:
            title.update("Project")
        else:
            count = len(result[0])
            label = f"Project — {count} match" + ("" if count == 1 else "es")
            if truncated:
                label += f" (first {FILTER_LIMIT})"
            title.update(label)
        tree.reload()
        if result is not None:
            tree.expand_matches()

    def find_in_files(self) -> None:
        """Push the project-wide text search; the chosen match opens in an
        editor subtab with the occurrence selected."""

        def on_result(hit: SearchHit | None) -> None:
            if hit is not None:
                self.open_path(hit.path,
                               location=(hit.line, hit.spans[0][0], hit.spans[0][1]))

        self.app.push_screen(FindInFilesModal(self.repo_path), on_result)

    # ---- file management -----------------------------------------------------------

    def new_file(self, at: Path | None) -> None:
        """Prompt for a name and create an empty file near the tree cursor:
        inside a selected directory, beside a selected file."""
        base = at if at is not None else self.repo_path
        if not base.is_dir():
            base = base.parent

        def on_result(name: str | None) -> None:
            if name:
                self.create_file(base, name)

        self.app.push_screen(
            FileNameModal(
                f"New file in {self._display(base)} — subdirectories in the "
                "name are created as needed.",
                title="New file",
            ),
            on_result,
        )

    def create_file(self, base: Path, name: str) -> None:
        path = self._resolve(base, name)
        if path is None:
            return
        if path.exists():
            self.notify(f"{self._display(path)} already exists",
                        severity="warning", title="Explorer")
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self.refresh_tree()
        self.open_path(path)

    def new_folder(self, at: Path | None) -> None:
        """Prompt for a name and create a folder near the tree cursor:
        inside a selected directory, beside a selected file."""
        base = at if at is not None else self.repo_path
        if not base.is_dir():
            base = base.parent

        def on_result(name: str | None) -> None:
            if name:
                self.create_folder(base, name)

        self.app.push_screen(
            FileNameModal(
                f"New folder in {self._display(base)} — nested folders in the "
                "name are created as needed.\n\nNote: git only tracks files, "
                "so an empty folder won't appear in Local Changes until it "
                "has one.",
                title="New folder",
                placeholder="Folder name",
            ),
            on_result,
        )

    def create_folder(self, base: Path, name: str) -> None:
        path = self._resolve(base, name)
        if path is None:
            return
        if path.exists():
            self.notify(f"{self._display(path)} already exists",
                        severity="warning", title="Explorer")
            return
        try:
            path.mkdir(parents=True)
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self.refresh_tree()

    def rename_entry(self, path: Path | None) -> None:
        """Prompt (prefilled) and rename the selected file or directory."""
        if path is None or path == self.repo_path:
            return

        def on_result(name: str | None) -> None:
            if name:
                self.rename_path(path, name)

        self.app.push_screen(
            FileNameModal(
                f"Rename {self._display(path)}.",
                initial=path.name,
                title="Rename",
            ),
            on_result,
        )

    def rename_path(self, path: Path, name: str) -> None:
        target = self._resolve(path.parent, name)
        if target is None or target == path:
            return
        if target.exists():
            self.notify(f"{self._display(target)} already exists",
                        severity="warning", title="Explorer")
            return
        if not self.flush_all():
            return  # don't rename under a buffer that couldn't be saved
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self._retarget_editors(path, target)
        self.refresh_tree()

    def delete_entry(self, path: Path | None) -> None:
        """Confirm, then delete the selected file (or empty directory)."""
        if path is None or path == self.repo_path:
            return
        if path.is_dir() and any(path.iterdir()):
            self.notify(f"{self._display(path)} is not empty — delete its "
                        "contents first", severity="warning", title="Explorer")
            return

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self.delete_path(path)

        kind = "directory" if path.is_dir() else "file"
        self.app.push_screen(
            ConfirmModal(
                f"Delete {self._display(path)}?\n\nThe {kind} is removed from "
                "disk. A tracked file can be restored with Rollback in Local "
                "Changes; untracked content is lost.",
                title="Delete",
            ),
            on_result,
        )

    def delete_path(self, path: Path) -> None:
        try:
            if path.is_dir():
                path.rmdir()  # empty directories only — checked before the modal
            else:
                path.unlink()
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        editor = self._editor_for(path)
        if editor is not None:
            # the file is gone: a pending autosave would recreate it, so the
            # buffer is discarded and its subtab closed
            editor.discard()
            pane = editor.query_ancestor(TabPane)
            if pane is not None and pane.id:
                self._remove_panes([pane.id])
        self.refresh_tree()

    # ---- helpers ---------------------------------------------------------------------

    def _resolve(self, base: Path, name: str) -> Path | None:
        """Resolve a user-typed name against a directory, refusing anything
        that would escape the repository work tree."""
        root = self.repo_path.resolve()
        path = (base / name).resolve()
        inside = path.is_relative_to(root) and path != root
        if not inside or ".git" in path.relative_to(root).parts:
            self.notify(f"{name!r} is not a valid name inside the repository",
                        severity="warning", title="Explorer")
            return None
        return path

    def _retarget_editors(self, old: Path, new: Path) -> None:
        """Keep open editors pointing at files that were just renamed,
        directly or via their parent directory."""
        for editor in self.query(EditorPanel):
            path = editor.path
            if path == old:
                editor.retarget(new)
            elif path.is_relative_to(old):
                editor.retarget(new / path.relative_to(old))
            else:
                continue
            self._refresh_tab_label(editor)

    def _display(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.repo_path)) or "the repository root"
        except ValueError:
            return str(path)
