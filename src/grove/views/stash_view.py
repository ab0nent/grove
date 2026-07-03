"""Stash tab: read-only list of stashes | files of the selected stash."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Static

from grove.git.models import FileChange, StashEntry
from grove.git.service import GitError, GitService
from grove.widgets.compare_screen import RangeDiffScreen, render_file
from grove.widgets.files_table import FilesTable


class StashView(Horizontal):
    BINDINGS = [("y", "copy_selection", "Copy path/hash")]

    def action_copy_selection(self) -> None:
        files = self.query_one("#stash-files", FilesTable)
        if files.has_focus:
            row = files.cursor_row
            if 0 <= row < len(self._files):
                path = self._files[row].path
                self.app.copy_to_clipboard(path)
                self.notify(f"Copied {path}", timeout=2)
            return
        if self._current is not None:
            self.app.copy_to_clipboard(self._current.sha)
            self.notify(f"Copied {self._current.sha[:8]}", timeout=2)

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._stashes: list[StashEntry] = []
        self._files: list[FileChange] = []
        self._current: StashEntry | None = None

    def compose(self) -> ComposeResult:
        stashes: DataTable = DataTable(cursor_type="row", id="stash-list")
        yield stashes
        with Vertical(id="stash-files-side"):
            yield Static(id="stash-files-header")
            yield FilesTable(cursor_type="row", show_header=False, id="stash-files")

    def on_mount(self) -> None:
        table = self.query_one("#stash-list", DataTable)
        table.add_column("Message", key="message")
        table.add_column("Branch", key="branch")
        table.add_column("Date", key="date")
        self.query_one("#stash-files", DataTable).add_column("file", key="file")
        self.refresh_stashes()

    @work(exclusive=True)
    async def refresh_stashes(self) -> None:
        try:
            stashes = await self.git.stashes()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        self._stashes = stashes
        table = self.query_one("#stash-list", DataTable)
        table.clear()
        for entry in stashes:
            message = Text(f"{entry.ref}  ", style="#e5c07b")
            message.append(entry.message)
            table.add_row(
                message,
                entry.branch or "",
                entry.authored_at.strftime("%d.%m.%Y, %H:%M"),
                key=entry.ref,
            )
        if stashes:
            self._current = stashes[0]
            self._show_files(stashes[0])
        else:
            self._current = None
            self._files = []
            self.query_one("#stash-files", DataTable).clear()
            self.query_one("#stash-files-header", Static).update(
                Text("No stashes", style="dim")
            )

    @work(exclusive=True, group="stash-files")
    async def _show_files(self, entry: StashEntry) -> None:
        try:
            files = await self.git.stash_files(entry)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        if self._current is not entry:
            return  # cursor moved on while loading
        self._files = files
        self.query_one("#stash-files-header", Static).update(
            f"Files in {entry.ref} — {len(files)} (Enter: diff)"
        )
        table = self.query_one("#stash-files", DataTable)
        table.clear()
        for change in files:
            table.add_row(render_file(change), key=change.path)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "stash-list":
            return
        index = event.cursor_row
        if 0 <= index < len(self._stashes):
            self._current = self._stashes[index]
            self._show_files(self._current)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "stash-files":
            return
        event.stop()
        index = event.cursor_row
        if self._current is not None and 0 <= index < len(self._files):
            self.app.push_screen(
                RangeDiffScreen(
                    self.git, f"{self._current.ref}^", self._current.ref, self._files[index]
                )
            )
