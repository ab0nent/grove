"""Compare two refs: commits only in the target, files that differ, per-file diffs.

The files pane follows the highlighted commit; 'f' toggles it to the full
merge-base range (A...B) view instead.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, RichLog, Static

from grove.git.diff import parse_diff
from grove.git.models import Commit, FileChange
from grove.git.service import GitError, GitService
from grove.ui import theme
from grove.widgets.commit_details import STATUS_STYLES
from grove.widgets.diff_render import HUNK_NAV_BINDINGS, DiffRenderer, HunkNavigation
from grove.widgets.diff_screen import CommitDiffScreen
from grove.widgets.files_table import FilesTable
from grove.widgets.footer import GroveFooter

MODAL_CLOSE = "[@click=screen.dismiss]✕ close[/]"


def modal_close() -> Static:
    close = Static(MODAL_CLOSE, classes="modal-close")
    close.tooltip = "Close (esc)"
    return close


def render_file(change: FileChange, current_theme=None) -> Text:
    path = PurePosixPath(change.path)
    text = Text(
        path.name,
        style=theme.status_style(
            current_theme,
            change.status,
            STATUS_STYLES.get(change.status, ""),
        ) if current_theme else STATUS_STYLES.get(change.status, ""),
    )
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class CompareScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("f", "toggle_files_scope", "Commit/all files",
                tooltip="Toggle the files pane between the highlighted commit's files "
                "and all files in the range"),
        Binding("escape", "dismiss", "Close", tooltip="Close this screen"),
        Binding("q", "dismiss", "Close", show=False),
    ]

    DEFAULT_CSS = """
    CompareScreen {
        align: center middle;
        background: $background 60%;
    }
    #compare-modal {
        width: 92%;
        height: 88%;
        border: round $primary;
        border-title-color: $text;
        border-subtitle-color: $text-muted;
        background: $surface;
    }
    #compare-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    #compare-commits {
        width: 55%;
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    #files-side {
        width: 45%;
        height: 1fr;
        border-left: solid $primary 30%;
    }
    #files-header {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $boost;
    }
    #compare-files {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    """

    def __init__(self, git: GitService, target: str, base: str = "HEAD") -> None:
        super().__init__()
        self.git = git
        self.base = base
        self.target = target
        self.files_scope = "commit"
        """``commit`` = files of the highlighted commit; ``range`` = all of A...B."""
        self._commits: list[Commit] = []
        self._range_files: list[FileChange] = []
        self._shown_files: list[FileChange] = []
        self._current_commit: Commit | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="compare-modal"):
            yield modal_close()
            with Horizontal():
                yield DataTable(cursor_type="row", id="compare-commits")
                with Vertical(id="files-side"):
                    yield Static(id="files-header")
                    yield FilesTable(cursor_type="row", show_header=False, id="compare-files")
            yield GroveFooter()

    def on_mount(self) -> None:
        container = self.query_one("#compare-modal", Vertical)
        container.border_title = f"Compare: {self.base} ↔ {self.target}"
        container.border_subtitle = "Enter on a file opens its diff · Esc to close"
        commits = self.query_one("#compare-commits", DataTable)
        commits.add_column("Subject", key="subject")
        commits.add_column("Author", key="author")
        commits.add_column("Date", key="date")
        self.query_one("#compare-files", DataTable).add_column("file", key="file")
        commits.focus()
        self._load()

    @work(exclusive=True)
    async def _load(self) -> None:
        try:
            self._commits = await self.git.log(f"{self.base}..{self.target}", limit=500)
            behind = await self.git.log(f"{self.target}..{self.base}", limit=500)
            self._range_files = await self.git.diff_range_files(self.base, self.target)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git compare")
            return
        commits = self.query_one("#compare-commits", DataTable)
        for commit in self._commits:
            commits.add_row(
                commit.subject,
                commit.author_name,
                commit.authored_at.strftime("%d.%m.%Y, %H:%M"),
                key=commit.sha,
            )
        self.query_one("#compare-modal", Vertical).border_subtitle = (
            f"{len(self._commits)} only in {self.target} · "
            f"{len(behind)} only in {self.base} · "
            f"{len(self._range_files)} files differ · Esc to close"
        )
        if self._commits:
            self._current_commit = self._commits[0]
            self._show_commit_files(self._commits[0])
        else:
            self.files_scope = "range"
            self._show_range_files()
        self.refresh_bindings()  # the f scope toggle gates on commits existing

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "toggle_files_scope" and not self._commits:
            return None  # no commits in the range: only the all-files view exists
        return True

    # ----- files pane ------------------------------------------------------

    def _populate_files(self, files: list[FileChange], header: str) -> None:
        self._shown_files = files
        self.query_one("#files-header", Static).update(header)
        table = self.query_one("#compare-files", DataTable)
        table.clear()
        for change in files:
            table.add_row(render_file(change, self.app.current_theme), key=f"{id(change)}")
        self.refresh_bindings()  # the table's d/enter gate on rows having landed

    def _show_range_files(self) -> None:
        self._populate_files(
            self._range_files,
            f"All files in {self.base}...{self.target} — {len(self._range_files)} (f: per commit)",
        )

    @work(exclusive=True, group="commit-files")
    async def _show_commit_files(self, commit: Commit) -> None:
        try:
            files = await self.git.commit_files(commit)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git show")
            return
        if self._current_commit is not commit or self.files_scope != "commit":
            return  # cursor moved on while we were loading
        self._populate_files(
            files,
            f"Files in {commit.short_sha} — {len(files)} (f: whole range)",
        )

    def action_toggle_files_scope(self) -> None:
        if self.files_scope == "commit":
            self.files_scope = "range"
            self._show_range_files()
        else:
            self.files_scope = "commit"
            if self._current_commit is not None:
                self._show_commit_files(self._current_commit)

    # ----- events ----------------------------------------------------------

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "compare-commits":
            return
        index = event.cursor_row
        if 0 <= index < len(self._commits):
            self._current_commit = self._commits[index]
            if self.files_scope == "commit":
                self._show_commit_files(self._current_commit)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "compare-files":
            return
        event.stop()
        index = event.cursor_row
        if not (0 <= index < len(self._shown_files)):
            return
        change = self._shown_files[index]
        if self.files_scope == "commit" and self._current_commit is not None:
            self.app.push_screen(CommitDiffScreen(self.git, self._current_commit, change))
        else:
            self.app.push_screen(RangeDiffScreen(self.git, self.base, self.target, change))

class RangeDiffScreen(HunkNavigation, ModalScreen[None]):
    BINDINGS = [
        *HUNK_NAV_BINDINGS,
        Binding("s", "toggle_layout", "Split/unified",
                tooltip="Switch the diff between unified and side-by-side layout"),
        Binding("escape", "dismiss", "Close", tooltip="Close this screen"),
        Binding("q", "dismiss", "Close", show=False),
    ]

    DEFAULT_CSS = """
    RangeDiffScreen {
        align: center middle;
        background: $background 60%;
    }
    #range-diff-modal {
        width: 90%;
        height: 90%;
        border: round $primary;
        border-title-color: $text;
        border-subtitle-color: $text-muted;
        background: $surface;
    }
    #range-diff-modal RichLog {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
    }
    #range-diff-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    """

    def __init__(self, git: GitService, base: str, target: str, change: FileChange) -> None:
        super().__init__()
        self.git = git
        self.base = base
        self.target = target
        self.change = change
        self.current_diff = None
        self.mode = "unified"

    def compose(self) -> ComposeResult:
        with Vertical(id="range-diff-modal"):
            yield modal_close()
            yield RichLog(highlight=False, markup=False, auto_scroll=False, wrap=False)
            yield GroveFooter()

    def on_mount(self) -> None:
        container = self.query_one("#range-diff-modal", Vertical)
        container.border_title = f"{self.change.path} — {self.base}...{self.target}"
        container.border_subtitle = f"{self.mode} (s) · Esc to close"
        self.query_one(RichLog).focus()
        self._load()

    def action_toggle_layout(self) -> None:
        self.mode = "split" if self.mode == "unified" else "unified"
        self.query_one("#range-diff-modal", Vertical).border_subtitle = (
            f"{self.mode} (s) · Esc to close"
        )
        if self.current_diff is not None:
            self._render_diff(self.current_diff)

    @work(exclusive=True)
    async def _load(self) -> None:
        try:
            text = await self.git.diff_range(self.base, self.target, self.change.path)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git diff")
            return
        diff = parse_diff(text)
        self.current_diff = diff
        added, removed = diff.stats
        self.query_one("#range-diff-modal", Vertical).border_title = (
            f"{self.change.path} — {self.base}...{self.target}  [+{added} −{removed}]"
        )
        self._render_diff(diff)

    def _render_diff(self, diff) -> None:
        log = self.query_one(RichLog)
        log.clear()
        self._hunk_offsets = []
        try:
            if diff.is_binary:
                log.write(Text("Binary file — no text diff", style="dim"))
                return
            if not diff.hunks:
                log.write(Text("No text differences", style="dim"))
                return
            renderer = DiffRenderer(
                self.change.path,
                dark=self.app.current_theme.dark,
                theme_name=self.app.theme,
            )
            width = log.size.width - 2 if log.size.width > 10 else 140
            for line in renderer.render(diff, self.mode, width):
                log.write(line)
            log.scroll_home(animate=False)
            self._hunk_offsets = renderer.hunk_offsets
        finally:
            self.refresh_bindings()  # the n/p hunk keys gate on hunks existing
