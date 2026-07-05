"""Left pane of Local Changes: the list of uncommitted files."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.theme import Theme
from textual.widgets import DataTable, Static

from grove.git.models import WorkingChange
from grove.git.service import GitError, GitService
from grove.ui import theme
from grove.widgets.ai_progress import AIProgress
from grove.widgets.ai_summary_card import AISummaryCard
from grove.widgets.commit_panel import CommitPanel

STATUS_STYLES = {
    "A": theme.GREEN,
    "M": theme.BLUE,
    "D": "dim strike",
    "R": theme.CYAN,
    "T": theme.PURPLE,
    "?": theme.YELLOW,
    "U": theme.RED,
}

# status → legend word, in display order; each word renders in its own color
LEGEND_STATUSES = [
    ("M", "modified"),
    ("A", "added"),
    ("D", "deleted"),
    ("R", "renamed"),
    ("T", "typechange"),
    ("?", "untracked"),
    ("U", "conflict"),
]


def legend_text() -> Text:
    """Two-line key for the file list: what the colors mean, what a mark means."""
    text = Text()
    text.append("● ", style=theme.PRIMARY)
    text.append("in commit/stash · space (un)selects\n", style="dim")
    for index, (status, word) in enumerate(LEGEND_STATUSES):
        if index:
            text.append(" ")
        text.append(word, style=STATUS_STYLES[status])
    return text


def themed_legend_text(current_theme: Theme) -> Text:
    text = Text()
    text.append("● ", style=theme.primary_style(current_theme))
    text.append("in commit/stash · space (un)selects\n", style="dim")
    for index, (status, word) in enumerate(LEGEND_STATUSES):
        if index:
            text.append(" ")
        text.append(
            word,
            style=theme.status_style(current_theme, status, STATUS_STYLES[status]),
        )
    return text


def render_change(
    change: WorkingChange, selected: bool = False, current_theme: Theme | None = None
) -> Text:
    path = PurePosixPath(change.path)
    primary = theme.primary_style(current_theme) if current_theme else theme.PRIMARY
    status_style = (
        theme.status_style(current_theme, change.status, STATUS_STYLES.get(change.status, ""))
        if current_theme
        else STATUS_STYLES.get(change.status, "")
    )
    text = Text("● " if selected else "  ", style=primary)
    text.append(path.name, style=status_style)
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class ChangesListPanel(Vertical):
    BINDINGS = [
        Binding("space", "toggle_select", "Select",
                tooltip="Mark or unmark the file — a commit takes exactly the marked files"),
        Binding("c", "commit", "Commit",
                tooltip="Focus the commit message editor below the file list"),
        Binding("s", "stash", "Stash",
                tooltip="Stash all local changes (asks for an optional message)"),
        Binding("t", "track", "Add to VCS",
                tooltip="Start tracking the selected untracked file (git add)"),
        Binding("u", "untrack", "Untrack",
                tooltip="Stop tracking a newly added file — it stays on disk"),
        Binding("i", "ignore", "Ignore",
                tooltip="Add the selected untracked file to the repo's .gitignore"),
        Binding("x", "delete", "Delete",
                tooltip="Delete the selected untracked file from disk (asks to confirm)"),
        Binding("z", "rollback", "Rollback",
                tooltip="Discard the file's uncommitted changes, restoring HEAD (asks to confirm)"),
        Binding("h", "file_history", "History",
                tooltip="Show the selected file's commit history"),
        Binding("o", "open_in_explorer", "Explorer",
                tooltip="Open the selected file in the Explorer tab's editor"),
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
        # paths the user explicitly unmarked — tracked files are marked by
        # default (JetBrains-style), so refreshes must not re-mark these
        self._unmarked: set[str] = set()
        self._loaded = False

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", show_header=False)
        legend = Static(themed_legend_text(self.app.current_theme), id="changes-legend")
        legend.border_title = "Legend"  # rendered on the section's top border
        legend.display = False  # shown by refresh_status once there are changes
        yield legend
        panel = CommitPanel()
        panel.display = False
        yield panel
        # the commit-message draft's strip; the id disambiguates it from the
        # AIProgress embedded in the summary card below
        yield AIProgress(id="draft-progress")
        # the working-tree summary lands here, below the commit section —
        # mirroring the card under the commit details in the Log tab
        yield AISummaryCard()

    def on_mount(self) -> None:
        self.border_title = "Changes"
        self.app.theme_changed_signal.subscribe(self, self._on_theme_changed)
        self.query_one(DataTable).add_column("file", key="file")
        self.refresh_status()

    def _on_theme_changed(self, current_theme: Theme) -> None:
        self.query_one("#changes-legend", Static).update(themed_legend_text(current_theme))
        self._render_rows()

    def _render_rows(self) -> None:
        table = self.query_one(DataTable)
        current_theme = self.app.current_theme
        for change in self._changes:
            table.update_cell(
                change.path,
                "file",
                render_change(change, change.path in self._selected, current_theme),
            )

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
        try:
            self._apply_status(changes)
        except NoMatches:
            return  # app teardown can prune children while git runs; any may be gone

    def _apply_status(self, changes: list[WorkingChange]) -> None:
        # the commit section and legend only show when there is something to
        # commit; the AI-draft button can appear later (health check finishes
        # after mount)
        commit_panel = self.query_one(CommitPanel)
        commit_panel.display = bool(changes)
        commit_panel.refresh_ai_gate()
        self.query_one("#changes-legend", Static).display = bool(changes)
        if self._loaded and changes == self._changes:
            return  # nothing moved; don't disturb cursor or diff panel
        self._loaded = True
        table = self.query_one(DataTable)
        row = table.cursor_row
        previous_path = self._changes[row].path if 0 <= row < len(self._changes) else None
        self._changes = changes
        # tracked changes are marked by default (JetBrains-style checkboxes);
        # untracked files stay unmarked unless the user explicitly marks them,
        # and explicit unmarks survive refreshes
        self._unmarked &= {change.path for change in changes}
        self._selected = {
            change.path
            for change in changes
            if change.status != "?" and change.path not in self._unmarked
        } | (self._selected & {change.path for change in changes if change.status == "?"})
        table.clear()
        for change in changes:
            table.add_row(
                render_change(
                    change,
                    change.path in self._selected,
                    self.app.current_theme,
                ),
                key=change.path,
            )
        if not changes:
            self.post_message(self.Emptied())
            self.screen.refresh_bindings()  # every file key gates off with the list empty
            return
        try:
            index = table.get_row_index(previous_path)
        except Exception:
            index = 0
        table.move_cursor(row=index, animate=False)
        # explicit post: RowHighlighted won't fire if the index is unchanged,
        # but the file's diff content may have — the diff panel must reload
        self.post_message(self.FileSelected(changes[index]))
        # same reason: statuses may have changed under an unmoved cursor
        self.screen.refresh_bindings()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        index = event.cursor_row
        if 0 <= index < len(self._changes):
            self.post_message(self.FileSelected(self._changes[index]))
        # the footer keys are gated on the highlighted file's status
        # (check_action below), and gates only re-evaluate on an explicit refresh
        self.screen.refresh_bindings()

    def _selected_change(self) -> WorkingChange | None:
        row = self.query_one(DataTable).cursor_row
        return self._changes[row] if 0 <= row < len(self._changes) else None

    def action_file_history(self) -> None:
        from grove.widgets.history_screen import FileHistoryScreen

        change = self._selected_change()
        if change is not None and change.status != "?":  # untracked files have no history
            self.app.push_screen(FileHistoryScreen(self.git, change.path))

    def action_open_in_explorer(self) -> None:
        change = self._selected_change()
        if change is None:
            return
        target = self.git.repo_path / change.path
        if not target.is_file():  # a deleted change has nothing on disk to open
            self.notify(f"{change.path} is not in the working tree", timeout=3)
            return
        self.app.open_in_explorer(target)

    def action_toggle_select(self) -> None:
        change = self._selected_change()
        if change is None:
            return
        if change.path in self._selected:
            self._selected.discard(change.path)
            self._unmarked.add(change.path)
        else:
            self._selected.add(change.path)
            self._unmarked.discard(change.path)
        table = self.query_one(DataTable)
        table.update_cell(
            change.path,
            "file",
            render_change(change, change.path in self._selected, self.app.current_theme),
        )
        if table.cursor_row < len(self._changes) - 1:  # advance for fast marking
            table.move_cursor(row=table.cursor_row + 1, animate=False)
        # marks feed the status gates too (an action targets marked files first)
        self.screen.refresh_bindings()

    def _targets(self, statuses: set[str]) -> list[str]:
        """Marked files with an eligible status, else the cursor file if eligible."""
        eligible = {c.path for c in self._changes if c.status in statuses}
        targets = sorted(self._selected & eligible)
        if not targets:
            change = self._selected_change()
            if change is not None and change.status in statuses:
                targets = [change.path]
        return targets

    # footer key → the statuses it can act on, mirroring each action's _targets call
    _ACTION_STATUSES = {
        "track": {"?"},
        "ignore": {"?"},
        "delete": {"?"},
        "untrack": {"A"},
        "rollback": {"M", "D", "T", "R"},
    }

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Only offer keys that would act (JetBrains-style: actions follow the
        selection) — the footer stays short and every key shown actually works.
        The gates depend on the cursor, the marks, and the statuses, so the
        highlight handler, the mark toggle, and the status refresh all call
        refresh_bindings()."""
        focused = self.screen.focused
        if focused is not None and any(
            isinstance(node, CommitPanel) for node in focused.ancestors_with_self
        ):
            return None  # the letters are text in the commit message editor
        statuses = self._ACTION_STATUSES.get(action)
        if statuses is not None:
            return bool(self._targets(statuses)) or None
        if action in ("file_history", "open_in_explorer"):
            change = self._selected_change()
            if change is None:
                return None
            if action == "file_history":  # untracked files have no history
                return change.status != "?" or None
            return change.status != "D" or None  # a deleted file has nothing on disk
        if action in ("toggle_select", "commit", "stash"):
            return bool(self._changes) or None
        return True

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

    def action_ignore(self) -> None:
        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to ignore", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.ignore_files(targets),
            f"Added {count} file{'s' if count != 1 else ''} to .gitignore",
            ".gitignore",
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

    def _commit_targets(self) -> list[str]:
        """Marked committable paths. Tracked changes are marked by default, so
        this is "everything except untracked" until the user adjusts the marks —
        untracked files are only ever committed when explicitly marked."""
        eligible = {c.path for c in self._changes if c.status in self.COMMITTABLE}
        return sorted(self._selected & eligible)

    def action_commit(self) -> None:
        # `c` moves into the commit section; commit itself is the panel's
        # explicit ctrl+s / button press with a non-empty message
        if self._changes:
            self.query_one(CommitPanel).focus_message()

    def on_commit_panel_commit_requested(self, event: CommitPanel.CommitRequested) -> None:
        event.stop()
        targets = self._commit_targets()
        if not targets:
            self.notify("Nothing to commit — mark files with space", timeout=3)
            return
        self._commit(targets, event.message, push=event.push)

    def on_commit_panel_generate_requested(self, event: CommitPanel.GenerateRequested) -> None:
        event.stop()
        targets = set(self._commit_targets())
        target_changes = [c for c in self._changes if c.path in targets]
        if not target_changes:
            self.notify("Nothing to commit — mark files with space", timeout=3)
            return
        self._generate_message(target_changes)

    @work(exclusive=True, group="ai-commit")
    async def _generate_message(self, changes: list[WorkingChange]) -> None:
        from grove.ai import AIError

        progress = self.query_one("#draft-progress", AIProgress)
        token = progress.start("[AI] Generating commit message")
        try:
            diff = await self.git.combined_working_diff(changes)
            message = await self.app.ai.generate_commit_message(diff)
        except (GitError, AIError) as error:
            self.notify(str(error), severity="error", title="AI")
            return
        finally:
            progress.stop(token)
        # drafted only: the user still edits and explicitly commits it
        self.query_one(CommitPanel).set_message(message)

    @work(exclusive=True, group="file-mutate")
    async def _commit(self, paths: list[str], message: str, *, push: bool = False) -> None:
        try:
            await self.git.commit_changes(paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git commit")
            return
        self.query_one(CommitPanel).clear_message()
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
        if push:
            # Commit and Push: reuse the branch tree's sanctioned push flow —
            # its ConfirmModal (and the no-upstream publish second confirmation)
            # is still required before anything reaches the remote
            self.app.query_one(BranchTreePanel).action_push()

    def action_stash(self) -> None:
        from grove.widgets.stash_modal import StashModal

        if not self._changes:
            self.notify("Nothing to stash", timeout=2)
            return
        count = len(self._selected) or len(self._changes)
        scope = "selected" if self._selected else "changed"
        summary = f"Stash {count} {scope} file{'s' if count != 1 else ''}"
        # the files about to be stashed, so the modal's [AI] Generate can diff them
        targets = [c for c in self._changes if not self._selected or c.path in self._selected]
        self.app.push_screen(StashModal(summary, changes=targets), self._on_stash_message)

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
