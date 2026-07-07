"""Step 7 — local-only changelists.

Changelists are pure Grove state layered over the Local Changes mark model:
named buckets that group changed files. They never run a git command, so these
tests also assert that assigning a file leaves ``git status`` byte-identical.
"""

from textual.widgets import DataTable

from grove.app import GroveApp
from grove.state import DEFAULT_CHANGELIST, GroveState, state_path
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_panel import CommitPanel
from grove.widgets.diff_view import DiffPanel
from tests.conftest import git


# ---- pure state module ---------------------------------------------------------------


def test_state_defaults():
    state = GroveState()
    assert state.changelists == {DEFAULT_CHANGELIST: []}
    assert state.active_changelist == DEFAULT_CHANGELIST


def test_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    state = GroveState()
    assert state.create("wip") is True
    assert state.create("wip") is False  # duplicate
    assert state.assign("a.txt", "wip") is True
    assert state.set_active("wip") is True
    state.save(repo)

    assert state_path(repo).exists()
    reloaded = GroveState.load(repo)
    assert list(reloaded.changelists) == [DEFAULT_CHANGELIST, "wip"]
    assert reloaded.changelists["wip"] == ["a.txt"]
    assert reloaded.active_changelist == "wip"


def test_state_grouped_and_list_of():
    state = GroveState()
    state.create("wip")
    state.assign("b.txt", "wip")
    # a.txt is unassigned -> falls into the active (default) bucket
    assert state.list_of("a.txt") == DEFAULT_CHANGELIST
    assert state.list_of("b.txt") == "wip"
    grouped = state.grouped(["a.txt", "b.txt"])
    assert grouped == [(DEFAULT_CHANGELIST, ["a.txt"]), ("wip", ["b.txt"])]


def test_state_assign_to_active_clears_membership():
    state = GroveState()
    state.create("wip")
    state.assign("a.txt", "wip")
    assert state.changelists["wip"] == ["a.txt"]
    # moving back to the active bucket removes the explicit assignment
    assert state.assign("a.txt", DEFAULT_CHANGELIST) is True
    assert state.changelists["wip"] == []
    assert state.list_of("a.txt") == DEFAULT_CHANGELIST


def test_state_rename_preserves_order_and_active():
    state = GroveState()
    state.create("wip")
    state.assign("a.txt", "wip")
    state.set_active("wip")
    assert state.rename("wip", "feature") is True
    assert list(state.changelists) == [DEFAULT_CHANGELIST, "feature"]
    assert state.changelists["feature"] == ["a.txt"]
    assert state.active_changelist == "feature"
    assert state.rename("feature", DEFAULT_CHANGELIST) is False  # collision


def test_state_delete_falls_files_back_and_recreates_default():
    state = GroveState()
    state.create("wip")
    state.assign("a.txt", "wip")
    state.set_active("wip")
    assert state.delete("wip") is True
    assert list(state.changelists) == [DEFAULT_CHANGELIST]
    assert state.active_changelist == DEFAULT_CHANGELIST  # active moved
    assert state.list_of("a.txt") == DEFAULT_CHANGELIST  # file fell back
    # deleting the last list recreates the default
    assert state.delete(DEFAULT_CHANGELIST) is True
    assert state.changelists == {DEFAULT_CHANGELIST: []}


def test_state_pin_all_fixes_unassigned():
    state = GroveState()
    state.create("wip")
    state.set_active("wip")
    # a.txt/b.txt are unassigned -> they'd fall into whatever is active
    assert state.pin_all(["a.txt", "b.txt"]) is True
    assert state.changelists["wip"] == ["a.txt", "b.txt"]  # pinned to active
    # now switching active leaves them put (they're explicit)
    state.set_active(DEFAULT_CHANGELIST)
    assert state.list_of("a.txt") == "wip"
    assert state.pin_all(["a.txt", "b.txt"]) is False  # nothing left to pin


def test_state_prune_drops_gone_paths():
    state = GroveState()
    state.create("wip")
    state.assign("a.txt", "wip")
    state.assign("b.txt", "wip")
    assert state.prune({"a.txt"}) is True
    assert state.changelists["wip"] == ["a.txt"]
    assert state.prune({"a.txt"}) is False  # nothing to drop


def test_state_load_tolerates_garbage(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    repo = tmp_path / "repo"
    path = state_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not json at all {")
    assert GroveState.load(repo).changelists == {DEFAULT_CHANGELIST: []}
    # a structurally wrong file normalizes back to the invariants
    path.write_text('{"changelists": {"wip": "oops"}, "active_changelist": "ghost"}')
    state = GroveState.load(repo)
    assert state.changelists == {"wip": []}
    assert state.active_changelist == "wip"  # active coerced to an existing list


# ---- UI ------------------------------------------------------------------------------


async def _open(app, pilot, changes):
    await pilot.press("1")
    panel = app.query_one(ChangesListPanel)
    for _ in range(50):
        if len(panel._changes) == changes:
            break
        await pilot.pause(0.05)
    assert len(panel._changes) == changes
    return panel


def _header_index(panel, name):
    return next(i for i, (kind, value) in enumerate(panel._rows)
               if kind == "header" and value == name)


async def test_single_changelist_shows_no_headers(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        # with the single default list there are no header rows — the layout is
        # identical to the pre-changelist file list
        assert panel._rows == [("file", "a.txt")]
        assert panel.query_one(DataTable).row_count == 1


async def test_new_changelist_adds_headers(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        panel._on_new_changelist("wip")
        await pilot.pause(0.1)
        kinds = {kind for kind, _ in panel._rows}
        assert "header" in kinds  # both changelists now shown as headers
        assert ("header", "wip") in panel._rows
        assert ("header", DEFAULT_CHANGELIST) in panel._rows
        assert ("file", "a.txt") in panel._rows


async def test_header_and_file_rendering_are_distinct(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")  # M — marked by default
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        panel._on_move_new("a.txt", "wip")
        await pilot.pause(0.1)
        table = panel.query_one(DataTable)

        # header: a ▾ chevron and a marked/total count — not the file ●/◐ mark
        header = table.get_cell(panel._HEADER_PREFIX + "wip", "file").plain
        assert header.startswith("▾ ")
        assert "wip" in header and "1/1" in header
        assert "●" not in header and "◐" not in header

        # file: indented under its header, still carrying the ● file mark
        cell = table.get_cell("a.txt", "file").plain
        assert cell.startswith(panel._FILE_INDENT)
        assert "●" in cell and "a.txt" in cell


async def test_move_file_survives_refresh(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        panel._on_move_new("a.txt", "wip")
        await pilot.pause(0.1)
        assert panel._state.list_of("a.txt") == "wip"

        # force a real status change so _apply_status rebuilds the table
        (repo / "b.txt").write_text("new\n")
        git(repo, "add", "b.txt")
        panel.refresh_status()
        for _ in range(50):
            if len(panel._changes) == 2:
                break
            await pilot.pause(0.05)
        # the assignment survives the refresh; b.txt lands in the active list
        assert panel._state.list_of("a.txt") == "wip"
        assert panel._state.list_of("b.txt") == DEFAULT_CHANGELIST


async def test_switching_active_does_not_move_existing_files(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    (repo / "c.txt").write_text("new\n")  # untracked
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 2)
        # both files sit in the default (active) list
        assert set(panel._group_paths(DEFAULT_CHANGELIST)) == {"a.txt", "c.txt"}

        panel._on_new_changelist("dev")  # a new, empty list; cursor lands on it
        await pilot.pause(0.1)
        table = panel.query_one(DataTable)
        table.move_cursor(row=_header_index(panel, "dev"), animate=False)
        await pilot.pause(0.05)
        panel.action_set_active_changelist()  # make dev active
        await pilot.pause(0.1)

        assert panel._state.active_changelist == "dev"
        # the bug was: every file jumped into the newly-active list. They must
        # stay in the list where they already were.
        assert set(panel._group_paths(DEFAULT_CHANGELIST)) == {"a.txt", "c.txt"}
        assert panel._group_paths("dev") == []


async def test_move_does_not_touch_git_status(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        before = git_status(repo)
        panel._on_move_new("a.txt", "wip")
        await pilot.pause(0.1)
        assert git_status(repo) == before  # grouping is pure Grove state


async def test_commit_marks_group_commits_only_those_files(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")  # M — marked by default
    (repo / "c.txt").write_text("new tracked\n")  # a fresh path, not in the fixture
    git(repo, "add", "c.txt")  # A — marked by default
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 2)
        panel._on_move_new("c.txt", "wip")  # c.txt -> its own bucket
        await pilot.pause(0.1)
        assert panel._selected == {"a.txt", "c.txt"}

        # unmark the whole "wip" group via space on its header
        table = panel.query_one(DataTable)
        table.move_cursor(row=_header_index(panel, "wip"), animate=False)
        await pilot.pause(0.05)
        await pilot.press("space")
        await pilot.pause(0.05)
        assert panel._selected == {"a.txt"}  # only the other bucket stays marked

        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("commit a only")
        commit_panel.action_commit()
        for _ in range(50):
            if len(panel._changes) == 1:
                break
            await pilot.pause(0.05)
        # only a.txt was committed; c.txt (its group unmarked) stays uncommitted
        assert [(c.status, c.path) for c in panel._changes] == [("A", "c.txt")]
        assert (await app.git.log(limit=1))[0].subject == "commit a only"


async def test_delete_changelist_falls_files_back(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        panel._on_move_new("a.txt", "wip")
        await pilot.pause(0.1)
        assert list(panel._state.changelists) == [DEFAULT_CHANGELIST, "wip"]

        table = panel.query_one(DataTable)
        table.move_cursor(row=_header_index(panel, "wip"), animate=False)
        await pilot.pause(0.05)
        panel.action_delete()  # non-empty bucket -> ConfirmModal
        await pilot.pause(0.2)
        await pilot.press("enter")  # confirm
        for _ in range(50):
            if list(panel._state.changelists) == [DEFAULT_CHANGELIST]:
                break
            await pilot.pause(0.05)
        # the bucket is gone, the file fell back to the active list, headers hide
        assert panel._state.list_of("a.txt") == DEFAULT_CHANGELIST
        assert panel._rows == [("file", "a.txt")]


async def test_changelists_visible_with_no_changes(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    # a pre-existing extra changelist and a clean working tree (no changes) —
    # the changelists must still be visible so they can be seen and managed
    GroveState(
        changelists={DEFAULT_CHANGELIST: [], "wip": []},
        active_changelist=DEFAULT_CHANGELIST,
    ).save(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        panel = app.query_one(ChangesListPanel)
        for _ in range(50):
            if panel._rows:
                break
            await pilot.pause(0.05)
        assert not panel._changes  # clean tree
        # both buckets show as header rows despite there being nothing to commit
        assert panel._rows == [("header", DEFAULT_CHANGELIST), ("header", "wip")]


async def test_reverting_all_changes_clears_diff_with_multiple_changelists(
    repo, tmp_path_factory, monkeypatch
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        diff = app.query_one(DiffPanel)
        for _ in range(50):
            if diff.current_diff is not None:
                break
            await pilot.pause(0.05)
        panel._on_new_changelist("dev")  # a second changelist so headers show
        await pilot.pause(0.1)
        assert diff.current_diff is not None  # a.txt's diff is on screen

        # revert every change on disk (back to HEAD content)
        (repo / "a.txt").write_text("one\nmore\n")
        panel.refresh_status()
        for _ in range(50):
            if not panel._changes:
                break
            await pilot.pause(0.05)
        # the changelists stay visible even with no changes (only their files are
        # gone), and the stale diff is cleared
        assert panel._rows == [("header", DEFAULT_CHANGELIST), ("header", "dev")]
        for _ in range(50):
            if diff.current_diff is None:
                break
            await pilot.pause(0.05)
        assert diff.current_diff is None


async def test_footer_gates_by_row_kind(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open(app, pilot, 1)
        panel._on_move_new("a.txt", "wip")
        await pilot.pause(0.1)
        table = panel.query_one(DataTable)

        # on a header row: changelist keys act, file keys don't
        table.move_cursor(row=_header_index(panel, "wip"), animate=False)
        await pilot.pause(0.05)
        assert panel.check_action("rename_changelist", ()) is True
        assert panel.check_action("set_active_changelist", ()) is True
        assert panel.check_action("delete", ()) is True  # deletes the changelist
        assert panel.check_action("move_to_changelist", ()) is None
        assert panel.check_action("rollback", ()) is None

        # on the file row: the reverse
        file_index = next(i for i, (kind, _) in enumerate(panel._rows) if kind == "file")
        table.move_cursor(row=file_index, animate=False)
        await pilot.pause(0.05)
        assert panel.check_action("move_to_changelist", ()) is True
        assert panel.check_action("rename_changelist", ()) is None
        assert panel.check_action("set_active_changelist", ()) is None


def git_status(repo) -> str:
    import subprocess

    return subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        check=True, capture_output=True, text=True,
        env={
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "PATH": "/usr/bin:/bin",
        },
    ).stdout
