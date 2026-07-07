"""Log tab: branches | commit graph | commit details."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal

from grove.git.service import GitService
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.commit_details import CommitDetailsPanel
from grove.widgets.commit_graph import CommitGraphPanel


class LogView(Horizontal):
    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git

    def compose(self) -> ComposeResult:
        yield BranchTreePanel(self.git)
        yield CommitGraphPanel(self.git)
        yield CommitDetailsPanel(self.git)

    def on_branch_tree_panel_branch_selected(self, message: BranchTreePanel.BranchSelected) -> None:
        message.stop()
        self.query_one(CommitGraphPanel).set_ref(message.ref)

    def on_commit_graph_panel_commit_selected(self, message: CommitGraphPanel.CommitSelected) -> None:
        message.stop()
        self.query_one(CommitDetailsPanel).show_commit(message.commit)
