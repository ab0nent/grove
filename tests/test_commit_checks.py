"""Step 8 — pre-commit checks.

The user configures a list of shell check commands in the per-repo state JSON
(``commit_checks``). Before Grove commits, it runs them in the repo root — the
user's own commands, run like the Terminal tab's shell, never through
``GitService`` — and gates the commit on the result: all pass → continue, any
fail → an explicit "commit anyway" escape hatch. Unconfigured, it has no effect.
"""

from textual.widgets import RichLog

from grove.app import GroveApp
from grove.state import GroveState, state_path
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.checks_modal import ChecksModal
from grove.widgets.commit_panel import CommitPanel


# ---- pure state --------------------------------------------------------------


def test_commit_checks_default_empty():
    assert GroveState().commit_checks == []


def test_commit_checks_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    repo.mkdir()
    GroveState(commit_checks=["uv run pytest -q", "uv run ruff check"]).save(repo)
    assert state_path(repo).exists()
    assert GroveState.load(repo).commit_checks == ["uv run pytest -q", "uv run ruff check"]


def test_commit_checks_normalize_drops_garbage(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    repo.mkdir()
    path = state_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"commit_checks": ["ok", "", 5, "  "]}')
    assert GroveState.load(repo).commit_checks == ["ok"]


# ---- UI ----------------------------------------------------------------------


async def _open_changes(app, pilot):
    await pilot.press("1")
    panel = app.query_one(ChangesListPanel)
    for _ in range(50):
        if panel._changes:
            break
        await pilot.pause(0.05)
    assert panel._changes
    return panel


async def _wait(pilot, predicate, tries=120):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.05)
    return False


async def test_passing_checks_commit_proceeds(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    GroveState(commit_checks=["true"]).save(repo)
    (repo / "a.txt").write_text("changed\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_changes(app, pilot)
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("passes checks")
        commit_panel.action_commit()
        assert await _wait(pilot, lambda: not panel._changes)
        assert (await app.git.log(limit=1))[0].subject == "passes checks"


async def test_no_checks_no_modal(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("changed\n")  # no commit_checks configured
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_changes(app, pilot)
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("no checks")
        commit_panel.action_commit()
        assert await _wait(pilot, lambda: not panel._changes)
        # the checks modal was never pushed
        assert not any(isinstance(screen, ChecksModal) for screen in app.screen_stack)
        assert (await app.git.log(limit=1))[0].subject == "no checks"


async def test_failing_checks_cancel_blocks_commit(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    # captured output must be shown for the failing command
    GroveState(commit_checks=["sh -c 'echo boom; exit 1'"]).save(repo)
    (repo / "a.txt").write_text("changed\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_changes(app, pilot)
        head_before = (await app.git.log(limit=1))[0].subject
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("should not land")
        commit_panel.action_commit()
        assert await _wait(
            pilot, lambda: isinstance(app.screen, ChecksModal) and app.screen._failed
        )
        log = app.screen.query_one("#checks-log", RichLog)
        text = "".join(strip.text for strip in log.lines)
        assert "boom" in text  # failing command's captured output is shown
        await pilot.press("escape")  # cancel
        await pilot.pause(0.2)
        assert not isinstance(app.screen, ChecksModal)
        assert panel._changes  # still uncommitted
        assert (await app.git.log(limit=1))[0].subject == head_before


async def test_failing_checks_commit_anyway_lands(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    GroveState(commit_checks=["false"]).save(repo)
    (repo / "a.txt").write_text("changed\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_changes(app, pilot)
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("commit anyway")
        commit_panel.action_commit()
        assert await _wait(
            pilot, lambda: isinstance(app.screen, ChecksModal) and app.screen._failed
        )
        await pilot.press("enter")  # commit anyway
        assert await _wait(pilot, lambda: not panel._changes)
        assert (await app.git.log(limit=1))[0].subject == "commit anyway"
