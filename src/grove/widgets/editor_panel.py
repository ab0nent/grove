"""One open file in the Explorer tab: the editor pane inside its subtab.

``EditorPanel`` owns the file path, the dirty flag, and the auto-save; its
optional companions are the ``BlameGutter`` (``ctrl+b`` annotations, the
diff panels' blame gutter for the file being edited) and, for markdown
files, a rendered preview cycled by ``ctrl+r``. Everything here writes only
what the user typed, never through ``GitService`` — see the Explorer view's
module docstring for how that sits with Grove's read-only story.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rich.segment import Segment
from rich.style import Style
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.message import Message
from textual.strip import Strip
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Markdown, TextArea
from textual.widgets.text_area import LanguageDoesNotExist, Selection

from grove.git.models import BlameLine
from grove.git.service import GitError
from grove.widgets.diff_render import (
    blame_annotation_width,
    blame_author_width,
    blame_cell,
)
from grove.widgets.explorer_search import EditorSearchBar

if TYPE_CHECKING:
    from grove.views.explorer_view import ExplorerView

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

    @property
    def _view(self) -> ExplorerView:
        # imported here, not at module level: the view composes this widget,
        # so the modules would otherwise import each other
        from grove.views.explorer_view import ExplorerView

        return self.query_ancestor(ExplorerView)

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
            self._view.open_path(target)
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
        self._view.focus_tree()

    def action_close(self) -> None:
        self._view.close_editor(self)

    def focus_editor(self) -> None:
        if self.view_mode == "preview":
            # the TextArea is hidden — the scrollable preview takes its place
            self.query_one(".editor-preview").focus()
        else:
            self.query_one(TextArea).focus()
