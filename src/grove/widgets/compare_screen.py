"""Compare two refs: commits only in the target, files that differ, per-file range diff."""

from __future__ import annotations

from pathlib import PurePosixPath

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, RichLog, Static

from grove.git.diff import parse_diff
from grove.git.models import Commit, FileChange
from grove.git.service import GitError, GitService
from grove.widgets.commit_details import STATUS_STYLES
from grove.widgets.diff_render import DiffRenderer

MODAL_CLOSE = "[@click=screen.dismiss]✕ close[/]"


def render_file(change: FileChange) -> Text:
    path = PurePosixPath(change.path)
    text = Text(path.name, style=STATUS_STYLES.get(change.status, ""))
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class CompareScreen(ModalScreen[None]):
    BINDINGS = [
        ("escape", "dismiss", "Close"),
        ("q", "dismiss", "Close"),
        ("y", "copy_sha", "Copy hash"),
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
    #compare-files {
        width: 45%;
        height: 1fr;
        background: $surface;
        border-left: solid $primary 30%;
        scrollbar-size-vertical: 1;
    }
    """

    def __init__(self, git: GitService, target: str, base: str = "HEAD") -> None:
        super().__init__()
        self.git = git
        self.base = base
        self.target = target
        self._commits: list[Commit] = []
        self._files: list[FileChange] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="compare-modal"):
            yield Static(MODAL_CLOSE, classes="modal-close")
            with Horizontal():
                yield DataTable(cursor_type="row", id="compare-commits")
                yield DataTable(cursor_type="row", show_header=False, id="compare-files")

    def on_mount(self) -> None:
        container = self.query_one("#compare-modal", Vertical)
        container.border_title = f"Compare: {self.base} ↔ {self.target}"
        container.border_subtitle = "Enter on a file to open its diff · Esc to close"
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
            self._files = await self.git.diff_range_files(self.base, self.target)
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
        files = self.query_one("#compare-files", DataTable)
        for change in self._files:
            files.add_row(render_file(change), key=change.path)
        self.query_one("#compare-modal", Vertical).border_subtitle = (
            f"{len(self._commits)} only in {self.target} · "
            f"{len(behind)} only in {self.base} · "
            f"{len(self._files)} files differ · Esc to close"
        )

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "compare-files":
            return
        event.stop()
        index = event.cursor_row
        if 0 <= index < len(self._files):
            self.app.push_screen(
                RangeDiffScreen(self.git, self.base, self.target, self._files[index])
            )

    def action_copy_sha(self) -> None:
        row = self.query_one("#compare-commits", DataTable).cursor_row
        if 0 <= row < len(self._commits):
            commit = self._commits[row]
            self.app.copy_to_clipboard(commit.sha)
            self.notify(f"Copied {commit.short_sha}", timeout=2)


class RangeDiffScreen(ModalScreen[None]):
    BINDINGS = [
        ("escape", "dismiss", "Close"),
        ("q", "dismiss", "Close"),
        ("s", "toggle_layout", "Split/unified"),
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
            yield Static(MODAL_CLOSE, classes="modal-close")
            yield RichLog(highlight=False, markup=False, auto_scroll=False, wrap=False)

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
        if diff.is_binary:
            log.write(Text("Binary file — no text diff", style="dim"))
            return
        if not diff.hunks:
            log.write(Text("No text differences", style="dim"))
            return
        renderer = DiffRenderer(self.change.path)
        width = log.size.width - 2 if log.size.width > 10 else 140
        for line in renderer.render(diff, self.mode, width):
            log.write(line)
        log.scroll_home(animate=False)
