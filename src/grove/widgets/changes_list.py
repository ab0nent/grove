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
    BINDINGS = [
        ("h", "file_history", "History"),
        ("y", "copy_path", "Copy path"),
    ]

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
        self._loaded = False

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", show_header=False)

    def on_mount(self) -> None:
        self.border_title = "Changes"
        self.query_one(DataTable).add_column("file", key="file")
        self.refresh_status()

    @work(exclusive=True)
    async def refresh_status(self) -> None:
        try:
            changes = await self.git.status()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git status")
            return
        if self._loaded and changes == self._changes:
            return  # nothing moved; don't disturb cursor or diff panel
        self._loaded = True
        table = self.query_one(DataTable)
        row = table.cursor_row
        previous_path = self._changes[row].path if 0 <= row < len(self._changes) else None
        self._changes = changes
        count = len(changes)
        self.border_title = f"Changes — {count} file{'s' if count != 1 else ''}"
        table.clear()
        for change in changes:
            table.add_row(render_change(change), key=change.path)
        if not changes:
            self.post_message(self.Emptied())
            return
        try:
            index = table.get_row_index(previous_path)
        except Exception:
            index = 0
        table.move_cursor(row=index, animate=False)
        # explicit post: RowHighlighted won't fire if the index is unchanged,
        # but the file's diff content may have — the diff panel must reload
        self.post_message(self.FileSelected(changes[index]))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        index = event.cursor_row
        if 0 <= index < len(self._changes):
            self.post_message(self.FileSelected(self._changes[index]))

    def _selected_change(self) -> WorkingChange | None:
        row = self.query_one(DataTable).cursor_row
        return self._changes[row] if 0 <= row < len(self._changes) else None

    def action_file_history(self) -> None:
        from grove.widgets.history_screen import FileHistoryScreen

        change = self._selected_change()
        if change is not None and change.status != "?":  # untracked files have no history
            self.app.push_screen(FileHistoryScreen(self.git, change.path))

    def action_copy_path(self) -> None:
        change = self._selected_change()
        if change is not None:
            self.app.copy_to_clipboard(change.path)
            self.notify(f"Copied {change.path}", timeout=2)
