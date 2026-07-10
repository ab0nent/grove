"""Step 6b — hunk-level commit UI (mark hunks in the diff panel, partial commit).

Drives GroveApp end-to-end: mark a hunk in the Local Changes diff panel and
commit, verifying the marked hunk lands in history while the rest stays in the
working tree and the user's real index is never touched (`git diff --cached`
empty).
"""

import subprocess

from textual.widgets import Button, DataTable, RichLog

from grove.app import GroveApp
from grove.widgets.changes_list import ChangesListPanel, render_change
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


def _two_hunk_repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "f.txt").write_text(_BASE)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "f.txt").write_text(_EDITED)
    return tmp_path


async def _open_changes(app, pilot):
    await pilot.pause(0.3)
    await pilot.press("1")
    panel = app.query_one(ChangesListPanel)
    table = panel.query_one(DataTable)
    for _ in range(50):
        if table.row_count == 1:
            break
        await pilot.pause(0.05)
    assert table.row_count == 1
    return panel


def test_render_change_shows_partial_marker():
    from grove.git.models import WorkingChange

    change = WorkingChange(status="M", path="f.txt")
    assert render_change(change, selected=True, partial=True).plain.startswith("◐ ")
    assert render_change(change, selected=True, partial=False).plain.startswith("● ")
    assert render_change(change, selected=False, partial=False).plain.startswith("  ")


async def test_set_hunk_selection_normalizes_whole_and_empty(tmp_path):
    repo = _two_hunk_repo(tmp_path)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = await _open_changes(app, pilot)
        assert "f.txt" in panel._selected  # tracked file marked whole by default

        panel.set_hunk_selection("f.txt", {0}, 2)  # partial (0 of 2) -> ◐, in commit
        assert panel._hunk_marks == {"f.txt": {0}}
        assert "f.txt" in panel._selected

        panel.set_hunk_selection("f.txt", {0, 1}, 2)  # all hunks -> whole file ●
        assert panel._hunk_marks == {}
        assert "f.txt" in panel._selected

        panel.set_hunk_selection("f.txt", set(), 2)  # nothing -> out of the commit
        assert panel._hunk_marks == {}
        assert "f.txt" not in panel._selected
        assert "f.txt" in panel._unmarked


async def test_mark_hunk_commits_only_that_hunk(tmp_path):
    repo = _two_hunk_repo(tmp_path)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = await _open_changes(app, pilot)
        assert [(c.status, c.path) for c in panel._changes] == [("M", "f.txt")]

        diff_panel = app.query_one(DiffPanel)
        for _ in range(50):  # wait for the diff to render its two hunks
            if len(diff_panel._hunk_offsets) == 2:
                break
            await pilot.pause(0.05)
        assert len(diff_panel._hunk_offsets) == 2
        # tracked file marked whole by default -> both hunks marked
        assert diff_panel._marked == {0, 1}

        # focus the diff and unmark the first hunk (view is at the top -> hunk 0)
        diff_panel.query_one(RichLog).focus()
        await pilot.pause(0.1)
        await pilot.press("space")
        await pilot.pause(0.1)
        assert diff_panel._marked == {1}
        assert panel._hunk_marks == {"f.txt": {1}}  # a partial selection now

        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("commit second hunk only")
        await pilot.pause(0.1)
        commit_panel.query_one("#commit-button", Button).press()
        for _ in range(80):
            if _git_out(repo, "log", "--oneline").count("\n") >= 2:
                break
            await pilot.pause(0.05)

        # the committed tree has the second edit only
        committed = _git_out(repo, "show", "HEAD:f.txt")
        assert "line11 CHANGED" in committed
        assert "line2 CHANGED" not in committed
        # the working tree keeps both edits; the first hunk is still uncommitted
        assert (repo / "f.txt").read_text() == _EDITED
        # the user's real index was never touched — nothing staged
        assert _git_out(repo, "diff", "--cached", "--name-only") == ""
        # partial marks reset after the commit (wait for _after_commit to run —
        # status stays "M f.txt" so there is no list change to poll on)
        for _ in range(50):
            if not panel._hunk_marks:
                break
            await pilot.pause(0.05)
        assert panel._hunk_marks == {}
        # f.txt is still listed as modified (the remaining first hunk)
        assert [(c.status, c.path) for c in panel._changes] == [("M", "f.txt")]


async def test_mark_trailing_hunk_when_whole_diff_fits(tmp_path):
    # regression: the two-hunk diff fits entirely on screen, so the view can
    # never scroll and every hunk header stays put. The old scroll-derived
    # "current hunk" was stuck on hunk 0, so only the first hunk was ever
    # markable; n must now advance the active hunk regardless of the clamp.
    repo = _two_hunk_repo(tmp_path)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = await _open_changes(app, pilot)
        diff_panel = app.query_one(DiffPanel)
        for _ in range(50):
            if len(diff_panel._hunk_offsets) == 2:
                break
            await pilot.pause(0.05)
        assert len(diff_panel._hunk_offsets) == 2
        assert diff_panel._marked == {0, 1}  # tracked file marked whole by default

        log = diff_panel.query_one(RichLog)
        log.focus()
        await pilot.pause(0.1)
        assert log.max_scroll_y == 0  # the whole diff fits: the view cannot scroll

        # step to the second hunk and toggle it — even though the scroll is pinned
        await pilot.press("n")
        await pilot.pause(0.1)
        assert diff_panel._active_hunk == 1
        assert log.scroll_offset.y == 0  # still pinned; only the active hunk moved
        # the active hunk's header is highlighted so the cursor is visible
        second_header = log.lines[diff_panel._hunk_offsets[1]]
        assert any("reverse" in str(seg.style) for seg in second_header)
        await pilot.press("space")
        await pilot.pause(0.1)
        # the *second* hunk toggled off (not the first, as the old bug did)
        assert diff_panel._marked == {0}
        assert panel._hunk_marks == {"f.txt": {0}}

        # and stepping back to the first hunk toggles it too
        await pilot.press("p")
        await pilot.pause(0.1)
        assert diff_panel._active_hunk == 0
        await pilot.press("space")
        await pilot.pause(0.1)
        assert diff_panel._marked == set()  # both hunks now unmarked
