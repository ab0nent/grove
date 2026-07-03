"""Pickaxe search (code:) and branch compare."""

from textual.widgets import DataTable, Tree

from grove.app import GroveApp
from grove.git.diff import parse_diff
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel, LogFilter
from grove.widgets.compare_screen import CompareScreen, RangeDiffScreen
from grove.widgets.diff_screen import CommitDiffScreen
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
    """Create a branch with two commits that main doesn't have."""
    git(repo, "checkout", "-b", "topic", "main~2")  # main~2 == initial commit
    (repo / "c.txt").write_text("topic work\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-m", "add c on topic")
    (repo / "d.txt").write_text("more topic work\n")
    git(repo, "add", "d.txt")
    git(repo, "commit", "-m", "add d on topic")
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


async def open_compare(app, pilot, branch="topic"):
    table = app.query_one(CommitGraphPanel).query_one(DataTable)
    for _ in range(60):
        if table.row_count:
            break
        await pilot.pause(0.05)
    tree = app.query_one("#branch-tree", Tree)
    tree.focus()
    tree.move_cursor(find_node(tree, branch))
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
    return commits, files


def files_header(app) -> str:
    return str(app.screen.query_one("#files-header").render())


async def test_compare_files_follow_selected_commit(repo):
    diverge(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(170, 48)) as pilot:
        commits, files = await open_compare(app, pilot)
        assert commits.row_count == 2  # add d, add c (newest first)
        subtitle = str(app.screen.query_one("#compare-modal").border_subtitle)
        assert "2 only in topic" in subtitle
        assert "3 only in HEAD" in subtitle  # edit a, add b, merge
        assert "2 files differ" in subtitle

        # files pane shows the highlighted commit's files (cursor on "add d")
        assert "Files in" in files_header(app)
        assert files.row_count == 1
        assert "d.txt" in str(files.get_row_at(0)[0])

        # moving the commit cursor switches the files pane
        commits.focus()
        await pilot.press("down")
        await pilot.pause(0.4)
        assert "c.txt" in str(files.get_row_at(0)[0])

        # context-aware copy: files table focused → path, commits table → hash
        copied: list[str] = []
        app.copy_to_clipboard = copied.append
        files.focus()
        await pilot.press("y")
        assert copied == ["c.txt"]
        commits.focus()
        await pilot.press("y")
        assert len(copied[-1]) == 40  # full commit sha

        # 'd' on a file opens the commit-scoped diff (Enter also works)
        files.focus()
        await pilot.press("d")
        await pilot.pause(0.5)
        assert isinstance(app.screen, CommitDiffScreen)
        assert "c.txt" in str(app.screen.query_one("#diff-modal").border_title)
        await pilot.press("escape")
        await pilot.pause(0.2)


async def test_compare_f_toggles_whole_range_scope(repo):
    diverge(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(170, 48)) as pilot:
        commits, files = await open_compare(app, pilot)

        await pilot.press("f")
        await pilot.pause(0.3)
        assert "All files" in files_header(app)
        assert files.row_count == 2  # c.txt + d.txt across the whole range

        files.focus()
        await pilot.press("enter")
        await pilot.pause(0.5)
        assert isinstance(app.screen, RangeDiffScreen)
        assert app.screen.current_diff.stats == (1, 0)
        await pilot.press("escape")
        await pilot.pause(0.2)

        await pilot.press("f")  # back to per-commit scope
        await pilot.pause(0.4)
        assert "Files in" in files_header(app)
        assert files.row_count == 1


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
