"""Auto-refresh: fingerprint change detection and targeted UI reloads."""

from textual.widgets import DataTable

from grove.app import GroveApp
from grove.git.service import GitService
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.terminal import Terminal
from tests.conftest import git


async def test_fingerprint_reacts_to_commits_and_worktree(repo):
    service = GitService(repo)
    repo_state, worktree_state = await service.fingerprint()

    (repo / "a.txt").write_text("changed\n")
    repo_state2, worktree_state2 = await service.fingerprint()
    assert repo_state2 == repo_state  # no new commits/refs
    assert worktree_state2 != worktree_state

    git(repo, "commit", "-am", "another commit")
    repo_state3, worktree_state3 = await service.fingerprint()
    assert repo_state3 != repo_state2
    assert worktree_state3 != worktree_state2  # worktree is clean again


async def wait_rows(pilot, table, count):
    for _ in range(60):
        if table.row_count == count:
            return
        await pilot.pause(0.05)
    raise AssertionError(f"expected {count} rows, got {table.row_count}")


async def test_poll_reloads_log_and_preserves_cursor(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_rows(pilot, table, 4)

        await app._poll_check()  # baseline
        table.move_cursor(row=1, animate=False)  # "edit a"
        await pilot.pause(0.1)

        (repo / "z.txt").write_text("z\n")
        git(repo, "add", "z.txt")
        git(repo, "commit", "-m", "external commit")

        await app._poll_check()
        await wait_rows(pilot, table, 5)
        await pilot.pause(0.2)
        # cursor followed the same commit, now one row further down
        assert table.cursor_row == 2


async def test_poll_refreshes_changes_list(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await app._poll_check()  # baseline

        panel = app.query_one(ChangesListPanel)
        assert "0 files" in str(panel.border_title)

        (repo / "a.txt").write_text("modified externally\n")
        await app._poll_check()
        for _ in range(60):
            if "1 file" in str(panel.border_title):
                break
            await pilot.pause(0.05)
        assert "1 file" in str(panel.border_title)


async def test_poll_without_changes_is_quiet(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_rows(pilot, table, 4)
        await app._poll_check()  # baseline
        table.move_cursor(row=2, animate=False)
        await pilot.pause(0.1)
        await app._poll_check()  # nothing changed
        await pilot.pause(0.2)
        assert table.cursor_row == 2
        assert table.row_count == 4


async def test_poll_paused_while_shell_has_focus(repo, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await app._poll_check()  # baseline
        baseline = app._worktree_state

        await pilot.press("4")  # Terminal tab spawns and focuses a shell
        for _ in range(100):
            if isinstance(app.focused, Terminal):
                break
            await pilot.pause(0.05)
        assert isinstance(app.focused, Terminal)

        (repo / "a.txt").write_text("changed while the shell had focus\n")
        await app._poll_check()  # skipped: no fingerprint while typing into a shell
        assert app._worktree_state == baseline

        app.action_show_tab("tab-local-changes")
        await pilot.pause(0.1)
        await app._poll_check()  # first tick after leaving the shell catches up
        assert app._worktree_state != baseline
        await pilot.pause(0.3)  # let the spawned refresh workers finish before teardown
