"""Opening a per-file diff from the Commit Details file tree."""

from textual.widgets import DataTable, RichLog, Tree

from grove.app import GroveApp
from grove.git.diff import parse_diff
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.diff_screen import CommitDiffScreen


async def test_commit_file_diff_merge_and_root(repo):
    service = GitService(repo)
    commits = await service.log()
    merge, root = commits[0], commits[-1]

    merge_files = await service.commit_files(merge)
    diff = parse_diff(await service.commit_file_diff(merge, merge_files[0]))
    assert diff.stats == (1, 0)  # b.txt added by the merged branch
    assert diff.hunks[0].lines[0].text == "two"

    root_files = await service.commit_files(root)
    diff = parse_diff(await service.commit_file_diff(root, root_files[0]))
    assert diff.stats == (1, 0)  # a.txt created in root commit
    assert diff.hunks[0].lines[0].text == "one"


async def prepare_details(app, pilot):
    table = app.query_one(CommitGraphPanel).query_one(DataTable)
    for _ in range(50):
        if table.row_count:
            break
        await pilot.pause(0.05)
    await pilot.pause(0.3)  # details of the merge commit load (file tree: b.txt)
    files_tree = app.query_one("#files-tree", Tree)
    files_tree.focus()
    await pilot.pause()


async def test_d_key_opens_diff_modal_and_esc_closes(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await prepare_details(app, pilot)
        await pilot.press("down", "enter")  # single select must NOT open the modal
        await pilot.pause(0.2)
        assert not isinstance(app.screen, CommitDiffScreen)

        await pilot.press("d")
        await pilot.pause(0.3)
        assert isinstance(app.screen, CommitDiffScreen)
        log = app.screen.query_one(RichLog)
        for _ in range(50):
            if log.lines:
                break
            await pilot.pause(0.05)
        assert log.lines
        assert "b.txt" in str(app.screen.query_one("#diff-modal").border_title)

        await pilot.press("escape")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, CommitDiffScreen)


async def test_double_click_opens_modal_and_close_control_closes_it(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await prepare_details(app, pilot)

        await pilot.click("#files-tree", offset=(4, 0))  # single click: no modal
        await pilot.pause(0.2)
        assert not isinstance(app.screen, CommitDiffScreen)

        await pilot.double_click("#files-tree", offset=(4, 0))
        await pilot.pause(0.3)
        assert isinstance(app.screen, CommitDiffScreen)

        close = app.screen.query_one(".modal-close")
        await pilot.click(".modal-close", offset=(close.size.width - 3, 0))
        await pilot.pause(0.2)
        assert not isinstance(app.screen, CommitDiffScreen)
