"""Grove — a JetBrains-style Git tool window for the terminal."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.widgets import TabbedContent, TabPane

from grove.git.service import GitError, GitService
from grove.views.changes_view import ChangesView
from grove.views.log_view import LogView
from grove.views.stash_view import StashView
from grove.widgets.footer import GroveFooter


class GroveApp(App):
    TITLE = "Grove"
    POLL_INTERVAL = 3.0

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
    ChangesListPanel {
        width: 32%;
        min-width: 28;
        border: round $primary 60%;
        border-title-color: $text;
    }
    ChangesListPanel DataTable {
        height: 100%;
        scrollbar-size-vertical: 1;
    }
    DiffPanel {
        width: 68%;
        border: round $primary 60%;
        border-title-color: $text;
    }
    DiffPanel RichLog {
        height: 100%;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
        background: $surface;
    }
    #stash-list {
        width: 55%;
        height: 100%;
        scrollbar-size-vertical: 1;
    }
    #stash-files-side {
        width: 45%;
        border-left: solid $primary 30%;
    }
    #stash-files-header {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $boost;
    }
    #stash-files {
        height: 1fr;
        scrollbar-size-vertical: 1;
    }
    """

    BINDINGS = [
        ("1", "show_tab('tab-local-changes')", "Changes"),
        ("2", "show_tab('tab-log')", "Log"),
        ("3", "show_tab('tab-stash')", "Stash"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        self.repo_path = repo_path
        self.git = GitService(repo_path)
        self.sub_title = str(repo_path)
        self._repo_state: str | None = None
        self._worktree_state: str | None = None

    def on_mount(self) -> None:
        self.set_interval(self.POLL_INTERVAL, self._poll)
        # land on the Log tab with the commit graph focused
        self.action_show_tab("tab-log")

    @work(exclusive=True, group="poll")
    async def _poll(self) -> None:
        await self._poll_check()

    async def _poll_check(self) -> None:
        """Auto-refresh: reload only what a repo/worktree fingerprint says has changed."""
        if len(self.screen_stack) > 1:
            return  # don't reshuffle data underneath a modal
        try:
            repo_state, worktree_state = await self.git.fingerprint()
        except GitError:
            return
        first_poll = self._repo_state is None
        repo_changed = not first_poll and repo_state != self._repo_state
        worktree_changed = not first_poll and worktree_state != self._worktree_state
        self._repo_state = repo_state
        self._worktree_state = worktree_state

        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        if repo_changed:
            self.query_one(BranchTreePanel).load_refs(keep_expanded=True)
            self.query_one(CommitGraphPanel).reload()
        if repo_changed or worktree_changed:
            # repo changes too: the Changes panel title shows the current branch,
            # which must track an external checkout even when status is unchanged
            self.query_one(ChangesView).refresh_status()
        if worktree_changed:
            self.query_one(StashView).refresh_stashes()

    def compose(self) -> ComposeResult:
        with TabbedContent(initial="tab-log"):
            with TabPane("Local Changes", id="tab-local-changes"):
                yield ChangesView(self.git)
            with TabPane("Log", id="tab-log"):
                yield LogView(self.git)
            with TabPane("Stash", id="tab-stash"):
                yield StashView(self.git)
        yield GroveFooter()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id == "tab-local-changes":
            self.query_one(ChangesView).refresh_status()
        elif event.pane.id == "tab-stash":
            self.query_one(StashView).refresh_stashes()

    def action_show_tab(self, pane_id: str) -> None:
        from textual.widgets import DataTable

        tabs = self.query_one(TabbedContent)
        tabs.active = pane_id
        # Move focus into the new pane immediately: if the old pane's (now hidden)
        # widget kept focus, Textual's focus reset would flip the active tab back.
        table = tabs.get_pane(pane_id).query(DataTable).first()
        table.focus()

    def refresh_all(self) -> None:
        """Reload every pane at once (used after branch checkout; the regular
        auto-refresh poll handles everything else)."""
        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        self.query_one(BranchTreePanel).load_refs()
        graph = self.query_one(CommitGraphPanel)
        graph.set_ref(graph._ref)
        self.query_one(ChangesView).refresh_status()
        self.query_one(StashView).refresh_stashes()


def main() -> None:
    path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
    try:
        check = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        print("grove: git executable not found — install git and ensure it is on PATH",
              file=sys.stderr)
        raise SystemExit(1) from None
    if check.returncode != 0:
        print(f"grove: not a git repository: {path}", file=sys.stderr)
        raise SystemExit(1)
    GroveApp(Path(check.stdout.strip())).run()


if __name__ == "__main__":
    main()
