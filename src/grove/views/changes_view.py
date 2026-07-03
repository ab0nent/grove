"""Local Changes tab: uncommitted files | unified diff."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal

from grove.git.service import GitService
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.diff_view import DiffPanel


class ChangesView(Horizontal):
    BINDINGS = [
        ("s", "toggle_layout", "Split/unified"),
        ("a", "toggle_annotations", "Annotate"),
    ]

    def action_toggle_layout(self) -> None:
        self.query_one(DiffPanel).action_toggle_layout()

    def action_toggle_annotations(self) -> None:
        self.query_one(DiffPanel).action_toggle_annotations()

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
        self.query_one(DiffPanel).show_change(message.change)

    def on_changes_list_panel_emptied(self, message: ChangesListPanel.Emptied) -> None:
        message.stop()
        self.query_one(DiffPanel).show_empty()

    def on_changes_list_panel_branch_loaded(self, message: ChangesListPanel.BranchLoaded) -> None:
        message.stop()
        self.query_one(DiffPanel).set_branch(message.branch)
