"""File history modal and copy-to-clipboard actions."""

from textual.widgets import DataTable, Tree

from grove.app import GroveApp
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.diff_screen import CommitDiffScreen
from grove.widgets.history_screen import FileHistoryScreen
from tests.conftest import git


async def test_service_file_history(repo):
    service = GitService(repo)
    history = await service.file_history("a.txt")
    assert [c.subject for c in history] == ["edit a", "initial"]


async def test_service_file_history_follows_renames(repo):
    git(repo, "mv", "a.txt", "renamed.txt")
    git(repo, "commit", "-m", "rename a")
    history = await GitService(repo).file_history("renamed.txt")
    assert [c.subject for c in history] == ["rename a", "edit a", "initial"]


async def load_log(app, pilot):
    table = app.query_one(CommitGraphPanel).query_one(DataTable)
    for _ in range(60):
        if table.row_count:
            break
        await pilot.pause(0.05)
    await pilot.pause(0.3)
    return table


async def test_history_modal_from_details_and_drill_down(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await load_log(app, pilot)

        files_tree = app.query_one("#files-tree", Tree)
        files_tree.focus()
        await pilot.pause()
        await pilot.press("down", "h")  # cursor onto b.txt, open history
        await pilot.pause(0.4)

        assert isinstance(app.screen, FileHistoryScreen)
        history_table = app.screen.query_one(DataTable)
        for _ in range(60):
            if history_table.row_count:
                break
            await pilot.pause(0.05)
        assert history_table.row_count == 1  # b.txt touched only by "add b"

        await pilot.press("enter")  # drill into the commit's diff
        await pilot.pause(0.4)
        assert isinstance(app.screen, CommitDiffScreen)

        await pilot.press("escape")
        await pilot.pause(0.1)
        assert isinstance(app.screen, FileHistoryScreen)
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert not isinstance(app.screen, FileHistoryScreen)


async def test_copy_actions(repo):
    app = GroveApp(repo)
    copied: list[str] = []
    app.copy_to_clipboard = copied.append
    async with app.run_test(size=(160, 48)) as pilot:
        await load_log(app, pilot)

        await pilot.press("y")  # log table focused: copy full sha of merge commit
        merge_sha = (await GitService(repo).log(limit=1))[0].sha
        assert copied == [merge_sha]

        await pilot.press("Y")  # copy subject
        assert copied[-1] == "merge feature/x"

        # copy path from the Local Changes list
        (repo / "a.txt").write_text("dirty\n")
        await pilot.press("1")
        await pilot.pause(0.5)
        await pilot.press("y")
        assert copied[-1] == "a.txt"
