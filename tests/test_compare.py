"""Pickaxe search (code:) and branch compare."""

from textual.widgets import DataTable, Tree

from grove.app import GroveApp
from grove.git.diff import parse_diff
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel, LogFilter
from grove.widgets.compare_screen import CompareScreen, RangeDiffScreen
from tests.conftest import git


def test_log_filter_code_prefix():
    assert LogFilter.parse("code: defaultBundlesState") == LogFilter(
        pickaxe="defaultBundlesState"
    )
    assert LogFilter.parse("code:x").active


async def test_service_pickaxe(repo):
    service = GitService(repo)
    assert [c.subject for c in await service.log(pickaxe="two")] == ["add b"]
    assert [c.subject for c in await service.log(pickaxe="more")] == ["edit a"]
    assert await service.log(pickaxe="never-existed") == []


async def test_service_diff_range(repo):
    service = GitService(repo)
    root = (await service.log())[-1].sha
    files = await service.diff_range_files(root, "main")
    assert [(f.status, f.path) for f in files] == [("M", "a.txt"), ("A", "b.txt")]
    diff = parse_diff(await service.diff_range(root, "main", "a.txt"))
    assert diff.stats == (1, 0)


def diverge(repo):
    """Create a branch with one commit that main doesn't have."""
    git(repo, "checkout", "-b", "topic", "main~2")  # main~2 == initial commit
    (repo / "c.txt").write_text("topic work\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-m", "add c on topic")
    git(repo, "checkout", "main")


def find_node(tree, data):
    def walk(node):
        if node.data == data:
            return node
        for child in node.children:
            if (found := walk(child)) is not None:
                return found
        return None

    return walk(tree.root)


async def test_compare_screen_and_range_diff(repo):
    diverge(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(170, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        for _ in range(60):
            if table.row_count:
                break
            await pilot.pause(0.05)

        tree = app.query_one("#branch-tree", Tree)
        node = find_node(tree, "topic")
        assert node is not None
        tree.focus()
        tree.move_cursor(node)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause(0.5)

        assert isinstance(app.screen, CompareScreen)
        commits = app.screen.query_one("#compare-commits", DataTable)
        files = app.screen.query_one("#compare-files", DataTable)
        for _ in range(60):
            if commits.row_count and files.row_count:
                break
            await pilot.pause(0.05)
        assert commits.row_count == 1  # "add c on topic"
        assert files.row_count == 1  # c.txt
        subtitle = str(app.screen.query_one("#compare-modal").border_subtitle)
        assert "1 only in topic" in subtitle
        assert "3 only in HEAD" in subtitle  # edit a, add b, merge

        files.focus()
        await pilot.press("enter")
        await pilot.pause(0.5)
        assert isinstance(app.screen, RangeDiffScreen)
        assert "c.txt" in str(app.screen.query_one("#range-diff-modal").border_title)
        assert app.screen.current_diff.stats == (1, 0)

        await pilot.press("escape")
        await pilot.pause(0.1)
        assert isinstance(app.screen, CompareScreen)
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert not isinstance(app.screen, CompareScreen)


async def test_compare_works_right_after_selecting_a_branch(repo):
    """Regression: selecting a branch reloaded the log and stole focus into the
    commit table, so a following 'c' never reached the branch tree."""
    diverge(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(170, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        for _ in range(60):
            if table.row_count:
                break
            await pilot.pause(0.05)

        tree = app.query_one("#branch-tree", Tree)
        tree.focus()
        tree.move_cursor(find_node(tree, "topic"))
        await pilot.pause()
        await pilot.press("enter")  # select the branch: log reloads to Log: topic
        await pilot.pause(0.4)
        assert tree.has_focus  # focus must stay in the tree
        await pilot.press("c")
        await pilot.pause(0.5)
        assert isinstance(app.screen, CompareScreen)


async def test_compare_on_head_is_rejected(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.5)
        tree = app.query_one("#branch-tree", Tree)
        node = find_node(tree, "HEAD")
        tree.focus()
        tree.move_cursor(node)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, CompareScreen)
