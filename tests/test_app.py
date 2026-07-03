"""Headless end-to-end tests of the Textual app via the test pilot."""

from textual.widgets import DataTable, Static, Tree

from grove.app import GroveApp
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.commit_details import CommitDetailsPanel
from grove.widgets.commit_graph import CommitGraphPanel


async def wait_for_rows(pilot, table):
    for _ in range(50):
        if table.row_count:
            return
        await pilot.pause(0.05)
    raise AssertionError("commit table never populated")


async def test_log_view_populates(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        assert table.row_count == 4

        # details panel follows the auto-selected first commit (the merge)
        await pilot.pause(0.2)
        meta = app.query_one("#commit-meta", Static)
        assert "merge feature/x" in str(meta.render())

        # branch tree contains grouped local branches and tags
        tree = app.query_one(BranchTreePanel).query_one(Tree)
        labels = collect_labels(tree.root)
        assert "HEAD → main" in labels  # current branch surfaced on the HEAD leaf
        panel = app.query_one(BranchTreePanel)
        assert "Branches · main" in str(panel.border_title)
        assert "Local" in labels and "Remote" not in labels  # no remotes in fixture
        assert "feature" in labels  # grouping folder for feature/x


def collect_labels(node, out=None):
    if out is None:
        out = []
    out.append(str(node.label).replace(" ✦", ""))
    for child in node.children:
        collect_labels(child, out)
    return out


async def test_branch_selection_filters_log(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        graph = app.query_one(CommitGraphPanel)
        table = graph.query_one(DataTable)
        await wait_for_rows(pilot, table)

        graph.set_ref("feature/x")
        await pilot.pause(0.3)
        assert table.row_count == 2  # initial + add b
        assert graph.border_title == "Log: feature/x"


async def test_details_show_changed_files(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        await pilot.pause(0.2)
        files_tree = app.query_one(CommitDetailsPanel).query_one("#files-tree", Tree)
        labels = collect_labels(files_tree.root)
        assert any("b.txt" in label for label in labels)  # merge vs first parent adds b.txt
