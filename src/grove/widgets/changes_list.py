"""Left pane of Local Changes: the list of uncommitted files."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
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
        ("c", "commit", "Commit"),
        ("s", "stash", "Stash"),
        ("t", "track", "Add to VCS"),
        ("u", "untrack", "Untrack"),
        ("x", "delete", "Delete"),
        ("z", "rollback", "Rollback"),
        ("h", "file_history", "History"),
    ]

    class FileSelected(Message):
        def __init__(self, change: WorkingChange) -> None:
            self.change = change
            super().__init__()

    class Emptied(Message):
        pass

    class BranchLoaded(Message):
        def __init__(self, branch: str) -> None:
            self.branch = branch
            super().__init__()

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
            branch = await self.git.current_branch()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git status")
            return
        count = len(changes)
        self.border_title = f"Changes — {count} file{'s' if count != 1 else ''}"
        # posted before the no-change early return: an external checkout can
        # move HEAD without touching the status, and the branch must still update
        self.post_message(self.BranchLoaded(branch))
        if self._loaded and changes == self._changes:
            return  # nothing moved; don't disturb cursor or diff panel
        self._loaded = True
        table = self.query_one(DataTable)
        row = table.cursor_row
        previous_path = self._changes[row].path if 0 <= row < len(self._changes) else None
        self._changes = changes
        self._selected &= {change.path for change in changes}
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

    def _targets(self, statuses: set[str]) -> list[str]:
        """Marked files with an eligible status, else the cursor file if eligible."""
        eligible = {c.path for c in self._changes if c.status in statuses}
        targets = sorted(self._selected & eligible)
        if not targets:
            change = self._selected_change()
            if change is not None and change.status in statuses:
                targets = [change.path]
        return targets

    def action_track(self) -> None:
        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to add", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.track_files(targets),
            f"Added {count} file{'s' if count != 1 else ''} to VCS",
            "git add",
        )

    def action_untrack(self) -> None:
        targets = self._targets({"A"})
        if not targets:
            self.notify("No added files to untrack", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.untrack_files(targets),
            f"Untracked {count} file{'s' if count != 1 else ''}",
            "git restore",
        )

    def action_delete(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to delete", timeout=2)
            return
        count = len(targets)

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.delete_files(targets),
                    f"Deleted {count} file{'s' if count != 1 else ''}",
                    "delete",
                )

        listing = "\n".join(targets[:8]) + ("\n…" if count > 8 else "")
        self.app.push_screen(
            ConfirmModal(
                f"Delete {count} untracked file{'s' if count != 1 else ''} from disk?"
                f"\n\n{listing}",
                title="Delete files",
            ),
            on_result,
        )

    def action_rollback(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        targets = self._targets({"M", "D", "T", "R"})
        if not targets:
            self.notify("No changes to roll back", timeout=2)
            return
        count = len(targets)

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.rollback_files(targets),
                    f"Rolled back {count} file{'s' if count != 1 else ''}",
                    "git restore",
                )

        listing = "\n".join(targets[:8]) + ("\n…" if count > 8 else "")
        self.app.push_screen(
            ConfirmModal(
                f"Roll back {count} file{'s' if count != 1 else ''} to HEAD?"
                f"\n\n{listing}\n\nUncommitted changes will be discarded.",
                title="Rollback",
            ),
            on_result,
        )

    @work(exclusive=True, group="file-mutate")
    async def _mutate(self, action: Callable[[], Awaitable[None]], done: str, title: str) -> None:
        try:
            await action()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=title)
            return
        self.notify(done, timeout=3)
        self.refresh_status()

    # statuses commit_changes accepts — everything but conflicted (U)
    COMMITTABLE = {"A", "M", "D", "R", "T", "?"}

    def action_commit(self) -> None:
        from grove.widgets.commit_modal import CommitModal

        eligible = {c.path for c in self._changes if c.status in self.COMMITTABLE}
        # untracked files are only committed when explicitly marked — a
        # commit-everything must not sweep in files the user never added
        targets = sorted(self._selected & eligible) or [
            c.path for c in self._changes if c.status in self.COMMITTABLE and c.status != "?"
        ]
        if not targets:
            self.notify("Nothing to commit", timeout=2)
            return
        count = len(targets)
        scope = "selected" if self._selected else "changed"
        summary = f"Commit {count} {scope} file{'s' if count != 1 else ''}"
        # WorkingChange objects for the target paths — the modal uses these to build a
        # diff for AI message generation (when AI is enabled and healthy)
        target_set = set(targets)
        target_changes = [c for c in self._changes if c.path in target_set]

        def on_message(message: str | None) -> None:
            if message:
                self._commit(targets, message)

        self.app.push_screen(
            CommitModal(summary, git=self.git, changes=target_changes), on_message
        )

    @work(exclusive=True, group="file-mutate")
    async def _commit(self, paths: list[str], message: str) -> None:
        try:
            await self.git.commit_changes(paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git commit")
            return
        self._selected.clear()
        count = len(paths)
        self.notify(f"Committed {count} file{'s' if count != 1 else ''}", timeout=3)
        self.refresh_status()
        # a commit moves HEAD — reload the repo-side panes right away instead
        # of waiting for the next auto-refresh poll
        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        for tree in self.app.query(BranchTreePanel):
            tree.load_refs(keep_expanded=True)
        for graph in self.app.query(CommitGraphPanel):
            graph.reload()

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
