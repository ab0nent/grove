"""Left pane of Local Changes: the list of uncommitted files."""

from __future__ import annotations

from pathlib import PurePosixPath

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable

from grove.git.models import WorkingChange
from grove.git.service import GitError, GitService

STATUS_STYLES = {
    "A": "#98c379",
    "M": "#61afef",
    "D": "dim strike",
    "R": "#56b6c2",
    "?": "#d19a66",
    "U": "#e06c75",
}


def render_change(change: WorkingChange) -> Text:
    path = PurePosixPath(change.path)
    text = Text(path.name, style=STATUS_STYLES.get(change.status, ""))
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class ChangesListPanel(Vertical):
    class FileSelected(Message):
        def __init__(self, change: WorkingChange) -> None:
            self.change = change
            super().__init__()

    class Emptied(Message):
        pass

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._changes: list[WorkingChange] = []

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", show_header=False)

    def on_mount(self) -> None:
        self.border_title = "Changes"
        self.query_one(DataTable).add_column("file", key="file")
        self.refresh_status()

    @work(exclusive=True)
    async def refresh_status(self) -> None:
        try:
            self._changes = await self.git.status()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git status")
            return
        count = len(self._changes)
        self.border_title = f"Changes — {count} file{'s' if count != 1 else ''}"
        table = self.query_one(DataTable)
        table.clear()
        for change in self._changes:
            table.add_row(render_change(change), key=change.path)
        if self._changes:
            self.post_message(self.FileSelected(self._changes[0]))
        else:
            self.post_message(self.Emptied())

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        index = event.cursor_row
        if 0 <= index < len(self._changes):
            self.post_message(self.FileSelected(self._changes[index]))
