"""M2: log filtering (text / hash / author) and branches-containing."""

from textual.widgets import DataTable, Input, Static

from grove.app import GroveApp
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel, LogFilter


def test_log_filter_parsing():
    assert LogFilter.parse("") == LogFilter()
    assert not LogFilter.parse("  ").active
    assert LogFilter.parse("fix thing") == LogFilter(grep="fix thing")
    assert LogFilter.parse("author: Ami") == LogFilter(author="Ami")
    assert LogFilter.parse("abc123f") == LogFilter(sha="abc123f")
    # hex-looking but too short, or with non-hex chars → text search
    assert LogFilter.parse("abc12") == LogFilter(grep="abc12")
    assert LogFilter.parse("fixup!") == LogFilter(grep="fixup!")


async def test_service_grep_and_author(repo):
    service = GitService(repo)
    greps = await service.log(grep="ADD B")  # case-insensitive, fixed string
    assert [c.subject for c in greps] == ["add b"]
    authored = await service.log(author="test user")
    assert len(authored) == 4
    assert await service.log(author="nobody") == []


async def test_service_branches_containing(repo):
    service = GitService(repo)
    commits = await service.log()
    root = commits[-1]
    assert set(await service.branches_containing(root.sha)) == {"main", "feature/x"}
    merge = commits[0]
    assert await service.branches_containing(merge.sha) == ["main"]


async def test_search_filters_table_and_escape_resets(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 4:
                break
            await pilot.pause(0.05)

        search = panel.query_one("#log-search", Input)
        search.focus()
        await pilot.pause()
        search.value = "add b"
        await pilot.press("enter")
        await pilot.pause(0.3)
        assert table.row_count == 1
        assert "(filtered)" in str(panel.border_title)

        search.focus()
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert table.row_count == 4
        assert search.value == ""


async def test_search_debounce_filters_without_enter(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 4:
                break
            await pilot.pause(0.05)

        search = panel.query_one("#log-search", Input)
        search.focus()
        await pilot.pause()
        search.value = "add b"
        # no Enter: the debounce timer should apply the filter on its own
        for _ in range(50):
            if table.row_count == 1:
                break
            await pilot.pause(0.05)
        assert table.row_count == 1
        assert "(filtered)" in str(panel.border_title)
        assert search.has_focus  # applying mid-typing must not steal focus


async def test_details_show_containing_branches(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        for _ in range(50):
            if table.row_count:
                break
            await pilot.pause(0.05)
        await pilot.pause(0.3)
        meta = str(app.query_one("#commit-meta", Static).render())
        assert "In 1 branch: main" in meta
