"""Grove — a JetBrains-style Git tool window for the terminal."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from textual.app import App, ComposeResult
from textual.widgets import Footer, Static, TabbedContent, TabPane

from grove.git.service import GitService
from grove.views.log_view import LogView


class GroveApp(App):
    TITLE = "Grove"

    CSS = """
    BranchTreePanel {
        width: 24%;
        min-width: 24;
        border: round $primary 60%;
        border-title-color: $text;
    }
    #branch-filter, #log-search {
        border: none;
        height: 1;
        margin: 0 1;
        background: $surface;
    }
    CommitGraphPanel {
        width: 46%;
        border: round $primary 60%;
        border-title-color: $text;
    }
    CommitGraphPanel DataTable {
        height: 100%;
        scrollbar-size-vertical: 1;
    }
    CommitDetailsPanel {
        width: 30%;
        border: round $primary 60%;
        border-title-color: $text;
    }
    #files-tree {
        height: 60%;
        border-bottom: solid $primary 30%;
    }
    #commit-meta-scroll {
        height: 40%;
        padding: 0 1;
    }
    Tree {
        scrollbar-size-vertical: 1;
    }
    .placeholder {
        width: 100%;
        height: 100%;
        content-align: center middle;
        color: $text-muted;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
    ]

    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        self.repo_path = repo_path
        self.git = GitService(repo_path)
        self.sub_title = str(repo_path)

    def compose(self) -> ComposeResult:
        with TabbedContent(initial="tab-log"):
            with TabPane("Local Changes", id="tab-local-changes"):
                yield Static("Local Changes — coming soon", classes="placeholder")
            with TabPane("Log", id="tab-log"):
                yield LogView(self.git)
        yield Footer()

    def action_refresh(self) -> None:
        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        self.query_one(BranchTreePanel).load_refs()
        graph = self.query_one(CommitGraphPanel)
        graph.set_ref(graph._ref)


def main() -> None:
    path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
    check = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        print(f"grove: not a git repository: {path}", file=sys.stderr)
        raise SystemExit(1)
    GroveApp(Path(check.stdout.strip())).run()


if __name__ == "__main__":
    main()
