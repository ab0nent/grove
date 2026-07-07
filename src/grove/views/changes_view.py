"""Local Changes tab: uncommitted files | unified diff."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.css.query import NoMatches

from grove.git.service import GitError, GitService
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_panel import CommitPanel
from grove.widgets.conflict_banner import ConflictBanner
from grove.widgets.diff_view import DiffPanel


class ChangesView(Horizontal):
    BINDINGS = [
        Binding("s", "toggle_layout", "Split/unified",
                tooltip="Switch the diff between unified and side-by-side layout"),
        Binding("a", "toggle_annotations", "Annotate",
                tooltip="Toggle per-line blame annotations (date, author, commit)"),
        Binding("g", "summarize", "[AI] Summarize",
                tooltip="Summarize the working-tree changes with AI"),
    ]

    def action_toggle_layout(self) -> None:
        self.query_one(DiffPanel).action_toggle_layout()

    def action_toggle_annotations(self) -> None:
        self.query_one(DiffPanel).action_toggle_annotations()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "summarize" and not self.app.ai_available:
            return None  # hide the footer key while AI is off
        try:
            panel = self.query_one(ChangesListPanel)
        except NoMatches:
            return None  # children not composed yet
        if not panel.has_changes():
            return None  # nothing in the diff panel to lay out, annotate, or summarize
        focused = self.screen.focused
        if focused is not None and any(
            isinstance(node, CommitPanel) for node in focused.ancestors_with_self
        ):
            return None  # the letters are text in the commit message editor
        if action == "toggle_annotations":
            change = panel._selected_change()
            # untracked files have no history to blame; a deleted file has no
            # working copy for git blame to read
            if change is None or change.status in ("?", "D"):
                return None
        return True

    def action_summarize(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        changes = self.query_one(ChangesListPanel).all_changes()
        if not changes:
            self.notify("No changes to summarize", timeout=2)
            return
        self._summarize(changes)

    @work(exclusive=True, group="ai-changes-summary")
    async def _summarize(self, changes) -> None:
        from grove.ai import AIError
        from grove.widgets.ai_summary_card import AISummaryCard

        card = self.query_one(AISummaryCard)  # the card under the commit section
        count = len(changes)
        title = f"Uncommitted changes — {count} file{'s' if count != 1 else ''}"
        token = card.start(title, "[AI] Summarizing changes")
        try:
            diff = await self.git.combined_working_diff(changes)
            summary = await self.app.ai.summarize_changes(diff)
        except (GitError, AIError) as error:
            card.cancel(token)
            self.notify(str(error), severity="error", title="AI")
            return
        card.show(token, summary)

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        # which conflict-capable operation (if any) is paused mid-conflict, so
        # the Continue/Abort handlers know which *_continue/*_abort to call
        self._pending_operation: str | None = None

    def compose(self) -> ComposeResult:
        yield ConflictBanner()  # docks top; hidden unless an op is pending
        yield ChangesListPanel(self.git)
        yield DiffPanel(self.git)

    def on_mount(self) -> None:
        # the poll's first tick doesn't refresh status, so surface a
        # pre-existing pending operation (a conflict left from a prior session)
        self._refresh_conflict_banner()

    def refresh_status(self) -> None:
        self.query_one(ChangesListPanel).refresh_status()
        self._refresh_conflict_banner()

    def set_staging_mode(self, enabled: bool) -> None:
        """Flip the panel's staging mode in place (the command-palette switcher)."""
        self.query_one(ChangesListPanel).set_staging_mode(enabled)

    @work(exclusive=True, group="conflict-banner")
    async def _refresh_conflict_banner(self) -> None:
        """Keep the pending-operation banner honest against the poll: is a
        merge/cherry-pick/revert/rebase paused, and how many conflicts remain? The
        detectors are cheap ``rev-parse`` reads; the U count only needs a status
        read when something is actually pending."""
        try:
            operation = await self.git.pending_operation()
            conflicts = (
                sum(1 for c in await self.git.status() if c.status == "U")
                if operation
                else 0
            )
        except GitError:
            return
        if not self.is_mounted:
            return
        self._pending_operation = operation
        try:
            self.query_one(ConflictBanner).update_state(operation, conflicts)
        except NoMatches:
            return

    # ---- conflict lifecycle (Continue / Abort of a kept conflict) ------------

    def on_conflict_banner_continue_requested(
        self, message: ConflictBanner.ContinueRequested
    ) -> None:
        message.stop()
        from grove.widgets.confirm_modal import ConfirmModal

        op = self._pending_operation
        if op is None:
            return
        detail = (
            "The rebase resumes replaying the remaining commits."
            if op == "rebase"
            else "A commit concluding it will be created."
        )
        self.app.push_screen(
            ConfirmModal(
                f"Continue the {op}? {detail}",
                title="Continue",
            ),
            lambda ok: self._continue(op) if ok else None,
        )

    def on_conflict_banner_abort_requested(
        self, message: ConflictBanner.AbortRequested
    ) -> None:
        message.stop()
        from grove.widgets.confirm_modal import ConfirmModal

        op = self._pending_operation
        if op is None:
            return
        self.app.push_screen(
            ConfirmModal(
                f"Abort the {op}? The pre-operation state is restored and any "
                "resolution so far is discarded.",
                title="Abort",
            ),
            lambda ok: self._abort(op) if ok else None,
        )

    @work(group="conflict-lifecycle")
    async def _continue(self, operation: str) -> None:
        method = {
            "merge": self.git.merge_continue,
            "cherry-pick": self.git.cherry_pick_continue,
            "revert": self.git.revert_continue,
            "rebase": self.git.rebase_continue,
        }[operation]
        try:
            await method()
        except GitError as error:
            self.notify(
                error.stderr.strip() or str(error),
                severity="error", title=f"{operation} --continue",
            )
            # a rebase --continue can stop again at the next conflicting commit;
            # recount so the banner reflects the new pending state immediately
            self._refresh_conflict_banner()
            return
        self.notify(f"{operation.capitalize()} completed", timeout=3)
        self.app.refresh_all()

    @work(group="conflict-lifecycle")
    async def _abort(self, operation: str) -> None:
        method = {
            "merge": self.git.merge_abort,
            "cherry-pick": self.git.cherry_pick_abort,
            "revert": self.git.revert_abort,
            "rebase": self.git.rebase_abort,
        }[operation]
        try:
            await method()
        except GitError as error:
            self.notify(
                error.stderr.strip() or str(error),
                severity="error", title=f"{operation} --abort",
            )
            return
        self.notify(f"{operation.capitalize()} aborted", timeout=3)
        self.app.refresh_all()

    def on_changes_list_panel_file_selected(self, message: ChangesListPanel.FileSelected) -> None:
        message.stop()
        if message.staged is not None:  # staging mode: diff the staged/unstaged side
            self.query_one(DiffPanel).show_change(message.change, staged=message.staged)
            return
        # carry the file's commit intent so the diff shows the right ● hunk marks
        selected, partial = self.query_one(ChangesListPanel).hunk_intent(message.change.path)
        self.query_one(DiffPanel).show_change(message.change, selected=selected, partial=partial)

    def on_diff_panel_hunk_selection_changed(
        self, message: DiffPanel.HunkSelectionChanged
    ) -> None:
        message.stop()
        self.query_one(ChangesListPanel).set_hunk_selection(
            message.path, message.marked, message.total
        )

    def on_diff_panel_hunk_stage_requested(
        self, message: DiffPanel.HunkStageRequested
    ) -> None:
        message.stop()
        self.query_one(ChangesListPanel).stage_hunk_at(
            message.path, message.index, message.staged
        )

    def on_changes_list_panel_emptied(self, message: ChangesListPanel.Emptied) -> None:
        message.stop()
        self.query_one(DiffPanel).show_empty()

    def on_changes_list_panel_branch_loaded(self, message: ChangesListPanel.BranchLoaded) -> None:
        message.stop()
        self.query_one(DiffPanel).set_branch(message.branch)

    def on_changes_list_panel_conflict_resolved(
        self, message: ChangesListPanel.ConflictResolved
    ) -> None:
        message.stop()
        self._refresh_conflict_banner()  # recount so Continue enables at zero
