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


def render_change(change: WorkingChange, selected: bool = False) -> Text:
    path = PurePosixPath(change.path)
    text = Text("● " if selected else "  ", style="#98c379")
    text.append(path.name, style=STATUS_STYLES.get(change.status, ""))
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class ChangesListPanel(Vertical):
    BINDINGS = [
        ("space", "toggle_select", "Select"),
        ("t", "stash", "Stash"),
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
        self._selected: set[str] = set()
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
        self._selected &= {change.path for change in changes}
        count = len(changes)
        self.border_title = f"Changes — {count} file{'s' if count != 1 else ''}"
        table.clear()
        for change in changes:
            table.add_row(
                render_change(change, change.path in self._selected), key=change.path
            )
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

    def action_toggle_select(self) -> None:
        change = self._selected_change()
        if change is None:
            return
        self._selected.symmetric_difference_update({change.path})
        table = self.query_one(DataTable)
        table.update_cell(
            change.path, "file", render_change(change, change.path in self._selected)
        )
        if table.cursor_row < len(self._changes) - 1:  # advance for fast marking
            table.move_cursor(row=table.cursor_row + 1, animate=False)

    def action_stash(self) -> None:
        from grove.widgets.stash_modal import StashModal

        if not self._changes:
            self.notify("Nothing to stash", timeout=2)
            return
        count = len(self._selected) or len(self._changes)
        scope = "selected" if self._selected else "changed"
        summary = f"Stash {count} {scope} file{'s' if count != 1 else ''}"
        self.app.push_screen(StashModal(summary), self._on_stash_message)

    def _on_stash_message(self, message: str | None) -> None:
        if message is None:
            return  # cancelled
        self._stash(sorted(self._selected) or None, message or None)

    @work(exclusive=True, group="stash")
    async def _stash(self, paths: list[str] | None, message: str | None) -> None:
        try:
            output = await self.git.stash_push(paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        if "No local changes" in output:
            self.notify("No local changes to save", timeout=3)
            return
        self._selected.clear()
        count = len(paths) if paths else len(self._changes)
        self.notify(f"Stashed {count} file{'s' if count != 1 else ''}", timeout=3)
        self.refresh_status()
        from grove.views.stash_view import StashView

        for view in self.app.query(StashView):
            view.refresh_stashes()
