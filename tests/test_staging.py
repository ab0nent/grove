"""Step 12 — opt-in staging mode.

12a (git layer): tests against real temporary repos (the `git()` helper mutates
test repos directly; `GitService` stays the read-only-plus-sanctioned surface
under test). The core guarantees: the staging methods touch only the real index
(the working tree is left exactly as it was), `commit_staged` commits exactly
the index and nothing else, and classic-mode `parse_status` is unaffected.

12b (UI): drive `GroveApp` with `staging_mode` on — the file list splits into
Staged / Unstaged / Untracked sections, `space` stages/unstages, and Commit runs
`commit_staged`; plus a flag-off snapshot proving classic mode is unchanged.
"""

import subprocess

import pytest
from textual.widgets import DataTable

from grove.app import GroveApp
from grove.git.service import GitError, GitService
from grove.git.status import parse_staging_status, parse_status
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_panel import CommitPanel
from grove.widgets.diff_view import DiffPanel
from tests.conftest import git

_ENV = {
    "GIT_AUTHOR_NAME": "Test User",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test User",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": "/usr/bin:/bin",
}

_BASE = "".join(f"line{i}\n" for i in range(1, 13))
# two edits nine lines apart -> two separate hunks under 3 lines of context
_EDITED = _BASE.replace("line2\n", "line2 CHANGED\n").replace("line11\n", "line11 CHANGED\n")


def _git_out(repo, *args) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=_ENV,
    ).stdout


@pytest.fixture()
def two_hunk_repo(tmp_path):
    """A committed 12-line file with two separated working-tree edits (unstaged)."""
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "f.txt").write_text(_BASE)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "f.txt").write_text(_EDITED)
    return tmp_path


# --- parse_staging_status (pure) ---------------------------------------------


async def test_parse_staging_status_splits_index_and_worktree_sides(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "both.txt").write_text("base\n")
    (tmp_path / "staged.txt").write_text("base\n")
    (tmp_path / "unstaged.txt").write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    # both.txt: staged edit + a further worktree edit -> MM
    (tmp_path / "both.txt").write_text("staged\n")
    git(tmp_path, "add", "both.txt")
    (tmp_path / "both.txt").write_text("worktree too\n")
    # staged.txt: staged only -> M.
    (tmp_path / "staged.txt").write_text("staged\n")
    git(tmp_path, "add", "staged.txt")
    # unstaged.txt: worktree only -> .M
    (tmp_path / "unstaged.txt").write_text("edited\n")
    # untracked
    (tmp_path / "new.txt").write_text("new\n")

    service = GitService(tmp_path)
    by_path = {c.path: c for c in await service.staging_status()}

    both = by_path["both.txt"]
    assert (both.index_status, both.worktree_status) == ("M", "M")
    assert both.is_staged and both.is_unstaged and not both.is_untracked

    staged = by_path["staged.txt"]
    assert (staged.index_status, staged.worktree_status) == ("M", ".")
    assert staged.is_staged and not staged.is_unstaged

    unstaged = by_path["unstaged.txt"]
    assert (unstaged.index_status, unstaged.worktree_status) == (".", "M")
    assert unstaged.is_unstaged and not unstaged.is_staged

    new = by_path["new.txt"]
    assert new.is_untracked and not new.is_staged and not new.is_unstaged


def test_parse_staging_status_records_renames():
    # "2 R. ... path\0origpath" — a fully-staged rename
    output = "2 R. N... 100644 100644 100644 aaa bbb R100 new.txt\0old.txt\0"
    changes = parse_staging_status(output)
    assert len(changes) == 1
    assert changes[0].path == "new.txt"
    assert changes[0].old_path == "old.txt"
    assert changes[0].index_status == "R"


def test_parse_staging_status_marks_unmerged():
    output = "u UU N... 100644 100644 100644 100644 h1 h2 h3 conflict.txt\0"
    changes = parse_staging_status(output)
    assert changes[0].is_conflicted
    assert changes[0].path == "conflict.txt"


def test_classic_parse_status_still_collapses_the_xy_pair(tmp_path):
    # an MM file collapses to "M" (index side wins) in the combined parse —
    # proving classic mode is untouched by the new split parser
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "f.txt").write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "f.txt").write_text("staged\n")
    git(tmp_path, "add", "f.txt")
    (tmp_path / "f.txt").write_text("worktree\n")
    output = _git_out(tmp_path, "status", "--porcelain=v2", "-z", "--untracked-files=all")
    combined = {c.path: c.status for c in parse_status(output)}
    assert combined["f.txt"] == "M"


# --- stage_files / unstage_files ---------------------------------------------


async def test_stage_files_stages_a_modified_file(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.stage_files(["f.txt"])
    # the whole file is now staged; nothing left unstaged
    assert _git_out(two_hunk_repo, "diff", "--cached", "--name-only").strip() == "f.txt"
    assert _git_out(two_hunk_repo, "diff", "--name-only").strip() == ""


async def test_stage_files_stages_an_untracked_file(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("x\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "new.txt").write_text("new\n")
    service = GitService(tmp_path)
    await service.stage_files(["new.txt"])
    assert _git_out(tmp_path, "diff", "--cached", "--name-only").strip() == "new.txt"


async def test_stage_files_refuses_unchanged_path(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="without a current change"):
        await service.stage_files(["nope.txt"])


async def test_unstage_files_round_trips(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.stage_files(["f.txt"])
    await service.unstage_files(["f.txt"])
    assert _git_out(two_hunk_repo, "diff", "--cached", "--name-only").strip() == ""
    # the change survives, back on the unstaged side
    assert _git_out(two_hunk_repo, "diff", "--name-only").strip() == "f.txt"


async def test_unstage_files_refuses_a_path_that_is_not_staged(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="without a staged change"):
        await service.unstage_files(["f.txt"])  # modified but not staged


# --- stage_hunk / unstage_hunk -----------------------------------------------


async def test_stage_hunk_stages_only_the_selected_hunk(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.stage_hunk("f.txt", [0])

    staged = _git_out(two_hunk_repo, "diff", "--cached", "--", "f.txt")
    assert "line2 CHANGED" in staged
    assert "line11 CHANGED" not in staged

    unstaged = _git_out(two_hunk_repo, "diff", "--", "f.txt")
    assert "line11 CHANGED" in unstaged
    assert "line2 CHANGED" not in unstaged

    # the working-tree file is untouched — both edits still on disk
    assert (two_hunk_repo / "f.txt").read_text() == _EDITED


async def test_unstage_hunk_returns_only_the_selected_hunk(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.stage_files(["f.txt"])  # both hunks staged
    await service.unstage_hunk("f.txt", [0])

    staged = _git_out(two_hunk_repo, "diff", "--cached", "--", "f.txt")
    assert "line11 CHANGED" in staged
    assert "line2 CHANGED" not in staged

    unstaged = _git_out(two_hunk_repo, "diff", "--", "f.txt")
    assert "line2 CHANGED" in unstaged
    assert "line11 CHANGED" not in unstaged

    assert (two_hunk_repo / "f.txt").read_text() == _EDITED


async def test_stage_hunk_refuses_untracked(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("x\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "new.txt").write_text("new\n")
    service = GitService(tmp_path)
    with pytest.raises(GitError, match="no unstaged change"):
        await service.stage_hunk("new.txt", [0])


async def test_stage_hunk_refuses_stale_index(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="no hunks selected"):
        await service.stage_hunk("f.txt", [7])


async def test_unstage_hunk_refuses_a_path_with_no_staged_change(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="no staged change"):
        await service.unstage_hunk("f.txt", [0])


# --- commit_staged -----------------------------------------------------------


async def test_commit_staged_commits_only_the_index(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("x\n")
    (tmp_path / "b.txt").write_text("y\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "a.txt").write_text("a changed\n")
    (tmp_path / "b.txt").write_text("b changed\n")

    service = GitService(tmp_path)
    await service.stage_files(["a.txt"])  # stage only a.txt
    await service.commit_staged("commit a only")

    # HEAD has a.txt's change, not b.txt's
    assert _git_out(tmp_path, "show", "HEAD:a.txt") == "a changed\n"
    assert _git_out(tmp_path, "show", "HEAD:b.txt") == "y\n"
    # b.txt's unstaged edit survives
    assert (tmp_path / "b.txt").read_text() == "b changed\n"
    assert _git_out(tmp_path, "log", "-1", "--format=%s").strip() == "commit a only"


async def test_commit_staged_refuses_empty_message(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.stage_files(["f.txt"])
    with pytest.raises(GitError, match="empty message"):
        await service.commit_staged("   ")


async def test_commit_staged_refuses_empty_index(two_hunk_repo):
    service = GitService(two_hunk_repo)  # f.txt modified but nothing staged
    with pytest.raises(GitError, match="nothing is staged"):
        await service.commit_staged("no-op")


async def test_commit_staged_refuses_mid_merge(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    git(tmp_path, "checkout", "-b", "other")
    (tmp_path / "a.txt").write_text("other\n")
    git(tmp_path, "commit", "-am", "other")
    git(tmp_path, "checkout", "main")
    (tmp_path / "a.txt").write_text("main\n")
    git(tmp_path, "commit", "-am", "main")
    subprocess.run(  # conflicting merge, left in progress
        ["git", "-C", str(tmp_path), "merge", "other"],
        capture_output=True,
        env=_ENV,
    )
    service = GitService(tmp_path)
    assert await service.pending_operation() == "merge"
    with pytest.raises(GitError, match="pending merge"):
        await service.commit_staged("should refuse")


# --- 12b: staging-mode UI ----------------------------------------------------


def _sfile(section, path):
    return ChangesListPanel._SFILE_SEP.join([section, path])


async def _open_staging(app, pilot, count):
    """Switch to Local Changes and wait for the staging split to load."""
    await pilot.press("1")
    panel = app.query_one(ChangesListPanel)
    for _ in range(60):
        if len(panel._staging) == count:
            break
        await pilot.pause(0.05)
    assert len(panel._staging) == count
    return panel


def _row_index(panel, kind, value):
    return next(i for i, row in enumerate(panel._rows) if row == (kind, value))


async def test_staging_mode_off_renders_classic_file_rows(repo, tmp_path_factory, monkeypatch):
    """Flag off (the default): rows are plain files, no section/staging rows —
    byte-identical to the classic list."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(ChangesListPanel)
        for _ in range(60):
            if panel._changes:
                break
            await pilot.pause(0.05)
        assert not panel._staging_mode
        assert panel._rows == [("file", "a.txt")]
        assert all(kind not in ("sheader", "sfile") for kind, _ in panel._rows)


async def test_staging_sections_place_files_by_side(repo, tmp_path_factory, monkeypatch):
    """A file staged *and* edited in the worktree shows in both Staged and
    Unstaged; a staged-only file only in Staged; an untracked file in Untracked."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    # a.txt: staged edit + a further worktree edit -> MM (both sides)
    (repo / "a.txt").write_text("one\nmore\nstaged\n")
    git(repo, "add", "a.txt")
    (repo / "a.txt").write_text("one\nmore\nworktree\n")
    # c.txt: staged-only new file -> A.
    (repo / "c.txt").write_text("new\n")
    git(repo, "add", "c.txt")
    # u.txt: untracked
    (repo / "u.txt").write_text("untracked\n")
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 3)
        rows = set(panel._rows)
        assert ("sheader", "Staged") in rows
        assert ("sheader", "Unstaged") in rows
        assert ("sheader", "Untracked") in rows
        # a.txt appears on both sides, c.txt staged only, u.txt untracked only
        assert ("sfile", _sfile("Staged", "a.txt")) in rows
        assert ("sfile", _sfile("Unstaged", "a.txt")) in rows
        assert ("sfile", _sfile("Staged", "c.txt")) in rows
        assert ("sfile", _sfile("Unstaged", "c.txt")) not in rows
        assert ("sfile", _sfile("Untracked", "u.txt")) in rows


async def test_space_stages_and_unstages_a_file(repo, tmp_path_factory, monkeypatch):
    """space on an Unstaged file stages it (git add); space on the Staged copy
    unstages it (git restore --staged) — the index is the selection."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("one\nmore\nedit\n")  # .M unstaged
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 1)
        table = panel.query_one(DataTable)

        # stage it: cursor on the Unstaged a.txt row, press space
        table.move_cursor(row=_row_index(panel, "sfile", _sfile("Unstaged", "a.txt")),
                          animate=False)
        await pilot.pause(0.05)
        await pilot.press("space")
        for _ in range(60):
            change = panel._staging_for("a.txt")
            if change is not None and change.is_staged:
                break
            await pilot.pause(0.05)
        assert _git_out(repo, "diff", "--cached", "--name-only").split() == ["a.txt"]

        # unstage it: cursor on the Staged a.txt row, press space
        table.move_cursor(row=_row_index(panel, "sfile", _sfile("Staged", "a.txt")),
                          animate=False)
        await pilot.pause(0.05)
        await pilot.press("space")
        for _ in range(60):
            if not _git_out(repo, "diff", "--cached", "--name-only").strip():
                break
            await pilot.pause(0.05)
        assert _git_out(repo, "diff", "--cached", "--name-only").strip() == ""


async def test_section_header_stages_all(repo, tmp_path_factory, monkeypatch):
    """space on the Unstaged section header stages every file in it."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "c.txt").write_text("base\n")  # a second committed file to edit
    git(repo, "add", "c.txt")
    git(repo, "commit", "-m", "add c")
    (repo / "a.txt").write_text("one\nmore\nedit\n")  # .M
    (repo / "c.txt").write_text("edited\n")  # .M
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 2)
        table = panel.query_one(DataTable)
        table.move_cursor(row=_row_index(panel, "sheader", "Unstaged"), animate=False)
        await pilot.pause(0.05)
        await pilot.press("space")
        for _ in range(60):
            staged = set(_git_out(repo, "diff", "--cached", "--name-only").split())
            if staged == {"a.txt", "c.txt"}:
                break
            await pilot.pause(0.05)
        assert set(_git_out(repo, "diff", "--cached", "--name-only").split()) == {"a.txt", "c.txt"}


async def test_commit_staged_from_ui_commits_only_the_index(repo, tmp_path_factory, monkeypatch):
    """Commit in staging mode runs commit_staged: the staged file lands in the
    new commit, an unstaged edit to another file is left untouched."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("one\nmore\nstaged\n")
    git(repo, "add", "a.txt")  # staged
    (repo / "c.txt").write_text("only-worktree\n")  # untracked, stays behind
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 2)
        commit_panel = panel.query_one(CommitPanel)
        assert commit_panel.display  # shown once something is staged
        commit_panel.set_message("commit staged a")
        commit_panel.action_commit()
        for _ in range(60):
            log = await app.git.log(limit=1)
            if log and log[0].subject == "commit staged a":
                break
            await pilot.pause(0.05)
        assert (await app.git.log(limit=1))[0].subject == "commit staged a"
        # a.txt's staged content is committed; c.txt is still untracked on disk
        assert _git_out(repo, "show", "HEAD:a.txt") == "one\nmore\nstaged\n"
        assert (repo / "c.txt").read_text() == "only-worktree\n"
        assert "c.txt" in _git_out(repo, "status", "--porcelain")


async def test_commit_refused_when_nothing_staged(repo, tmp_path_factory, monkeypatch):
    """With only unstaged edits, the commit panel stays hidden and a commit
    attempt is refused (nothing in the index)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "a.txt").write_text("one\nmore\nedit\n")  # unstaged only
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 1)
        assert not panel.query_one(CommitPanel).display  # nothing staged
        panel._request_staged_commit("noop", False)
        await pilot.pause(0.1)
        assert len(await app.git.log(limit=1)) == 1  # only the fixture's HEAD, no new commit


# --- 12c: hunk-level stage/unstage in the diff panel -------------------------


def _add_two_hunk_file(repo):
    """Commit a 12-line file, then leave two separated unstaged edits on it."""
    (repo / "f.txt").write_text(_BASE)
    git(repo, "add", "f.txt")
    git(repo, "commit", "-m", "add f")
    (repo / "f.txt").write_text(_EDITED)  # two unstaged hunks


async def _wait_for_hunks(pilot, diff, count):
    for _ in range(60):
        if diff.current_diff is not None and len(diff.current_diff.hunks) == count:
            break
        await pilot.pause(0.05)
    assert diff.current_diff is not None and len(diff.current_diff.hunks) == count


async def test_diff_panel_space_stages_the_current_hunk(repo, tmp_path_factory, monkeypatch):
    """Staging mode: space in the diff panel (viewing the unstaged side) stages
    exactly the top hunk into the index; the other hunk stays unstaged and the
    working tree keeps both edits (stage_hunk touches only the index)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    _add_two_hunk_file(repo)
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 1)
        table = panel.query_one(DataTable)
        table.move_cursor(row=_row_index(panel, "sfile", _sfile("Unstaged", "f.txt")),
                          animate=False)
        await pilot.pause(0.05)
        diff = app.query_one(DiffPanel)
        await _wait_for_hunks(pilot, diff, 2)
        assert diff._staged is False  # showing the unstaged side

        diff.query_one("RichLog").focus()  # the view is at the top -> hunk 0
        await pilot.pause(0.05)
        await pilot.press("space")
        for _ in range(60):
            if _git_out(repo, "diff", "--cached").strip():
                break
            await pilot.pause(0.05)
        cached = _git_out(repo, "diff", "--cached")
        assert "line2 CHANGED" in cached  # the first hunk was staged
        assert "line11 CHANGED" not in cached  # the second hunk was not
        assert (repo / "f.txt").read_text() == _EDITED  # working tree untouched


async def test_diff_panel_space_unstages_the_current_hunk(repo, tmp_path_factory, monkeypatch):
    """Staging mode: with both hunks staged, space on the staged side unstages
    exactly the top hunk (unstage_hunk); the other stays staged."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    _add_two_hunk_file(repo)
    git(repo, "add", "f.txt")  # stage both hunks; the worktree then equals the index
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 1)
        table = panel.query_one(DataTable)
        table.move_cursor(row=_row_index(panel, "sfile", _sfile("Staged", "f.txt")),
                          animate=False)
        await pilot.pause(0.05)
        diff = app.query_one(DiffPanel)
        await _wait_for_hunks(pilot, diff, 2)
        assert diff._staged is True  # showing the staged side

        diff.query_one("RichLog").focus()
        await pilot.pause(0.05)
        await pilot.press("space")
        for _ in range(60):
            if "line2 CHANGED" not in _git_out(repo, "diff", "--cached"):
                break
            await pilot.pause(0.05)
        cached = _git_out(repo, "diff", "--cached")
        assert "line2 CHANGED" not in cached  # the first hunk returned to unstaged
        assert "line11 CHANGED" in cached  # the second hunk stays staged
        assert (repo / "f.txt").read_text() == _EDITED  # working tree untouched


async def test_diff_panel_space_gated_off_for_untracked(repo, tmp_path_factory, monkeypatch):
    """An untracked file has no hunks to stage individually — the diff-panel
    space is gated off (it commits/stages whole from the file list)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
    (repo / "u.txt").write_text("line1\nline2\n")  # untracked
    app = GroveApp(repo)
    app.config.staging_mode = True
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _open_staging(app, pilot, 1)
        table = panel.query_one(DataTable)
        table.move_cursor(row=_row_index(panel, "sfile", _sfile("Untracked", "u.txt")),
                          animate=False)
        await pilot.pause(0.1)
        diff = app.query_one(DiffPanel)
        for _ in range(60):
            if diff._change is not None and diff._change.path == "u.txt":
                break
            await pilot.pause(0.05)
        assert diff.check_action("mark_hunk", ()) is None


async def test_runtime_switcher_rebuilds_pane_and_persists(repo, tmp_path_factory, monkeypatch):
    """The command-palette switcher (action_toggle_staging_mode) flips the mode
    live: classic file rows become the Staged/Unstaged/Untracked split without a
    restart, and the config change is saved."""
    xdg = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    (repo / "a.txt").write_text("edited\n")  # tracked worktree edit
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(ChangesListPanel)
        for _ in range(60):
            if panel._changes:
                break
            await pilot.pause(0.05)
        # starts classic: plain file row, no staging split
        assert not panel._staging_mode
        assert panel._rows == [("file", "a.txt")]

        app.action_toggle_staging_mode()
        for _ in range(60):
            if panel._staging_mode and panel._staging:
                break
            await pilot.pause(0.05)
        assert panel._staging_mode
        assert app.config.staging_mode is True
        # the pane rebuilt into the split without a restart
        assert ("sheader", "Unstaged") in set(panel._rows)
        assert ("sfile", _sfile("Unstaged", "a.txt")) in set(panel._rows)
        # classic mark state was dropped on the switch
        assert not panel._selected and not panel._hunk_marks
        # persisted to disk
        from grove.config import GroveConfig
        assert GroveConfig.load().staging_mode is True

        # and back again
        app.action_toggle_staging_mode()
        for _ in range(60):
            if not panel._staging_mode and panel._changes:
                break
            await pilot.pause(0.05)
        assert not panel._staging_mode
        assert app.config.staging_mode is False
        assert panel._rows == [("file", "a.txt")]
