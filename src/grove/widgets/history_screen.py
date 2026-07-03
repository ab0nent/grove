"""Modal screen with one file's commit history; Enter drills into a commit's diff."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Static

from grove.git.models import Commit, FileChange
from grove.git.service import GitError, GitService
from grove.widgets.diff_screen import CommitDiffScreen
from grove.widgets.files_table import FilesTable


class FileHistoryScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("y", "copy_sha", "Copy hash"),
        Binding("escape", "dismiss", "Close"),
        Binding("q", "dismiss", "Close", show=False),
    ]

    DEFAULT_CSS = """
    FileHistoryScreen {
        align: center middle;
        background: $background 60%;
    }
    #history-modal {
        width: 80%;
        height: 80%;
        border: round $primary;
        border-title-color: $text;
        border-subtitle-color: $text-muted;
        background: $surface;
    }
    #history-modal DataTable {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    #history-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    """

    def __init__(self, git: GitService, path: str) -> None:
        super().__init__()
        self.git = git
        self.path = path
        self._commits: list[Commit] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="history-modal"):
            yield Static("[@click=screen.dismiss]✕ close[/]", classes="modal-close")
            yield FilesTable(cursor_type="row")
            yield Footer()

    def on_mount(self) -> None:
        container = self.query_one("#history-modal", Vertical)
        container.border_title = f"History: {self.path}"
        container.border_subtitle = "Enter to open diff · Esc to close"
        table = self.query_one(DataTable)
        table.add_column("Hash", key="hash")
        table.add_column("Subject", key="subject")
        table.add_column("Author", key="author")
        table.add_column("Date", key="date")
        table.focus()
        self._load()

    @work(exclusive=True)
    async def _load(self) -> None:
        try:
            self._commits = await self.git.file_history(self.path)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git log")
            return
        table = self.query_one(DataTable)
        for commit in self._commits:
            table.add_row(
                commit.short_sha,
                commit.subject,
                commit.author_name,
                commit.authored_at.strftime("%d.%m.%Y, %H:%M"),
                key=commit.sha,
            )
        count = len(self._commits)
        self.query_one("#history-modal", Vertical).border_title = (
            f"History: {self.path} — {count} commit{'s' if count != 1 else ''}"
        )

    def _selected_commit(self) -> Commit | None:
        row = self.query_one(DataTable).cursor_row
        return self._commits[row] if 0 <= row < len(self._commits) else None

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        commit = self._selected_commit()
        if commit is not None:
            change = FileChange(status="M", path=self.path)
            self.app.push_screen(CommitDiffScreen(self.git, commit, change))

    def action_copy_sha(self) -> None:
        commit = self._selected_commit()
        if commit is not None:
            self.app.copy_to_clipboard(commit.sha)
            self.notify(f"Copied {commit.short_sha}", timeout=2)
