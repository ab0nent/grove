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
        if not panel._changes:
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
        changes = list(self.query_one(ChangesListPanel)._changes)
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

    def compose(self) -> ComposeResult:
        yield ChangesListPanel(self.git)
        yield DiffPanel(self.git)

    def refresh_status(self) -> None:
        self.query_one(ChangesListPanel).refresh_status()

    def on_changes_list_panel_file_selected(self, message: ChangesListPanel.FileSelected) -> None:
        message.stop()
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

    def on_changes_list_panel_emptied(self, message: ChangesListPanel.Emptied) -> None:
        message.stop()
        self.query_one(DiffPanel).show_empty()

    def on_changes_list_panel_branch_loaded(self, message: ChangesListPanel.BranchLoaded) -> None:
        message.stop()
        self.query_one(DiffPanel).set_branch(message.branch)
