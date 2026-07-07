"""M3: working-tree status, diff parsing, and the Local Changes tab."""

from textual.widgets import Button, DataTable, RichLog, TabbedContent

from grove.app import GroveApp
from grove.git.diff import parse_diff
from grove.git.service import GitService
from grove.git.status import parse_status
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_panel import CommitPanel
from grove.widgets.diff_view import DiffPanel
from tests.conftest import git

H = "a" * 40  # dummy object hash for porcelain records


def test_parse_status_ordinary_rename_untracked():
    output = "\0".join(
        [
            f"1 .M N... 100644 100644 100644 {H} {H} src/my app.py",  # path with space
            f"1 A. N... 000000 100644 100644 {H} {H} added.txt",
            f"2 R. N... 100644 100644 100644 {H} {H} R100 new/name.py",
            "old/name.py",
            "? untracked.txt",
            "",
        ]
    )
    changes = parse_status(output)
    assert [(c.status, c.path, c.old_path) for c in changes] == [
        ("A", "added.txt", None),
        ("R", "new/name.py", "old/name.py"),
        ("M", "src/my app.py", None),
        ("?", "untracked.txt", None),
    ]


def test_parse_status_empty():
    assert parse_status("") == []


def test_super_dark_change_rows_use_theme_status_colors():
    from grove.git.models import WorkingChange
    from grove.ui.theme import GROVE_SUPER_DARK_THEME
    from grove.widgets.changes_list import render_change

    row = render_change(
        WorkingChange(status="M", path="README.md"),
        selected=True,
        current_theme=GROVE_SUPER_DARK_THEME,
    )
    styles = [str(span.style) for span in row.spans]
    assert "#d4d4d4" in styles
    assert str(row.style) == "#525252"
    assert "#d97757" not in styles


def test_parse_status_ignores_generated_untracked_python_caches():
    output = "\0".join(
        [
            "? .pycache-check/Users/me/project/src/app.cpython-314.pyc",
            "? src/grove/__pycache__/app.cpython-314.pyc",
            "? real-change.py",
            "",
        ]
    )
    changes = parse_status(output)
    assert [(c.status, c.path) for c in changes] == [("?", "real-change.py")]


DIFF = """\
diff --git a/a.txt b/a.txt
index 1234567..89abcde 100644
--- a/a.txt
+++ b/a.txt
@@ -1,3 +1,3 @@
 one
-two
+2
 three
@@ -10,2 +10,3 @@ def context():
 ten
+ten and a half
 eleven
\\ No newline at end of file
"""


def test_parse_diff_hunks_line_numbers_and_stats():
    diff = parse_diff(DIFF)
    assert len(diff.hunks) == 2
    assert diff.stats == (2, 1)
    first, second = diff.hunks
    kinds = [(line.kind, line.old, line.new) for line in first.lines]
    assert kinds == [
        ("context", 1, 1),
        ("del", 2, None),
        ("add", None, 2),
        ("context", 3, 3),
    ]
    assert second.lines[1] == second.lines[1].__class__("add", None, 11, "ten and a half")
    assert second.lines[-1].kind == "meta"


def test_parse_diff_binary_and_empty():
    assert parse_diff("Binary files a/x.png and b/x.png differ\n").is_binary
    assert parse_diff("").hunks == []


def make_dirty(repo):
    (repo / "a.txt").write_text("one\nmore\nextra\n")  # modified (committed: one\nmore\n)
    (repo / "b.txt").unlink()  # deleted
    (repo / "brand-new.txt").write_text("hello\nworld\n")  # untracked


async def test_service_status_and_diffs(repo):
    make_dirty(repo)
    service = GitService(repo)
    changes = await service.status()
    assert [(c.status, c.path) for c in changes] == [
        ("M", "a.txt"),
        ("D", "b.txt"),
        ("?", "brand-new.txt"),
    ]

    modified = parse_diff(await service.diff_file(changes[0]))
    assert modified.stats == (1, 0)
    deleted = parse_diff(await service.diff_file(changes[1]))
    assert deleted.stats == (0, 1)
    untracked = parse_diff(await service.diff_file(changes[2]))
    assert untracked.stats == (2, 0)  # whole file shown as added


async def test_service_staged_change_included(repo):
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    changes = await GitService(repo).status()
    assert [(c.status, c.path) for c in changes] == [("A", "staged.txt")]


async def test_tab_activated_by_click_focuses_pane(repo):
    """Activating a tab via its header (not the 1-4 keys) must still move focus
    into the pane, or none of the panel key bindings are active until a click."""
    make_dirty(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        # a header click sets TabbedContent.active without going through
        # action_show_tab — only the TabActivated handler can move focus
        app.query_one(TabbedContent).active = "tab-local-changes"
        await pilot.pause(0.5)
        table = app.query_one(ChangesListPanel).query_one(DataTable)
        assert app.focused is table


async def test_changes_tab_end_to_end(repo):
    make_dirty(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        assert app.query_one(TabbedContent).active == "tab-local-changes"

        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 3:
                break
            await pilot.pause(0.05)
        assert table.row_count == 3
        assert "3 files" in str(panel.border_title)

        diff_panel = app.query_one(DiffPanel)
        assert str(diff_panel.border_subtitle) == "on main"
        await pilot.pause(0.3)
        assert diff_panel.current_diff is not None
        assert "a.txt" in str(diff_panel.border_title)
        log = diff_panel.query_one(RichLog)
        for _ in range(50):  # deferred writes flush on the first resize after tab shows
            if log.lines:
                break
            await pilot.pause(0.05)
        assert log.lines  # rendered something

        # moving the cursor switches the diff (list table already focused by the tab switch)
        await pilot.press("down", "down")
        await pilot.pause(0.4)
        assert "brand-new.txt" in str(diff_panel.border_title)
        assert diff_panel.current_diff.stats == (2, 0)


async def test_track_untrack_delete_cycle(repo):
    (repo / "brand-new.txt").write_text("hello\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "brand-new.txt")]

        await pilot.press("t")  # add to VCS
        for _ in range(50):
            if panel._changes and panel._changes[0].status == "A":
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("A", "brand-new.txt")]

        # 't' with no untracked file under the cursor is a no-op
        await pilot.press("t")
        await pilot.pause(0.3)
        assert [(c.status, c.path) for c in panel._changes] == [("A", "brand-new.txt")]

        await pilot.press("u")  # untrack: back to '?'
        for _ in range(50):
            if panel._changes and panel._changes[0].status == "?":
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "brand-new.txt")]
        assert (repo / "brand-new.txt").read_text() == "hello\n"

        await pilot.press("x")  # delete from disk, behind a confirmation modal
        await pilot.pause(0.3)
        await pilot.press("enter")
        for _ in range(50):
            if not panel._changes:
                break
            await pilot.pause(0.05)
        assert panel._changes == []
        assert not (repo / "brand-new.txt").exists()


async def test_ignore_key_adds_to_gitignore(repo):
    (repo / "brand-new.txt").write_text("hello\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "brand-new.txt")]

        await pilot.press("i")  # add to .gitignore — no confirmation needed
        for _ in range(50):
            if panel._changes and panel._changes[0].path == ".gitignore":
                break
            await pilot.pause(0.05)
        # the ignored file is gone from the list; the .gitignore edit replaces it
        assert [(c.status, c.path) for c in panel._changes] == [("?", ".gitignore")]
        assert (repo / ".gitignore").read_text() == "/brand-new.txt\n"
        assert (repo / "brand-new.txt").exists()  # still on disk, just ignored


async def test_rollback_key_discards_changes(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("M", "a.txt")]

        await pilot.press("z")  # rollback, behind a confirmation modal
        await pilot.pause(0.3)
        await pilot.press("enter")
        for _ in range(50):
            if not panel._changes:
                break
            await pilot.pause(0.05)
        assert panel._changes == []
        assert (repo / "a.txt").read_text() == "one\nmore\n"


async def test_footer_file_keys_follow_the_cursor_file_status(repo):
    from textual.widgets._footer import FooterKey

    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("hello\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 2)
        assert [(c.status, c.path) for c in panel._changes] == [
            ("M", "a.txt"),
            ("?", "new.txt"),
        ]

        def footer_actions():
            return {key.action for key in app.query(FooterKey)}

        # cursor on the modified file: the untracked-only keys hide
        actions = footer_actions()
        assert {"rollback", "file_history", "open_in_explorer"} <= actions
        assert not {"track", "ignore", "delete", "untrack"} & actions

        await pilot.press("down")  # onto the untracked file
        await pilot.pause(0.1)
        actions = footer_actions()
        assert {"track", "ignore", "delete", "open_in_explorer"} <= actions
        assert "file_history" not in actions  # untracked files have no history
        assert "untrack" not in actions
        # the modified file is marked by default, so rollback would still act on it
        assert "rollback" in actions


async def _changes_panel(app, pilot, rows):
    """Switch to Local Changes and wait for the file table to populate."""
    await pilot.press("1")
    panel = app.query_one(ChangesListPanel)
    table = panel.query_one(DataTable)
    for _ in range(50):
        if table.row_count == rows:
            break
        await pilot.pause(0.05)
    assert table.row_count == rows
    return panel


def test_every_status_has_a_color_and_a_legend_entry():
    # every status the file actions accept (T included) must render colored
    # and be explained in the legend — an uncolored status looks untracked-ish
    from grove.widgets.changes_list import LEGEND_STATUSES, STATUS_STYLES

    actionable = {"A", "M", "D", "R", "T", "?", "U"}
    assert actionable <= set(STATUS_STYLES)
    assert {s for s, _ in LEGEND_STATUSES} == set(STATUS_STYLES)


async def test_tracked_changes_marked_by_default_untracked_not(repo):
    from textual.widgets import Static

    (repo / "a.txt").write_text("edited\n")
    (repo / "other.txt").write_text("never added\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 2)
        assert panel._selected == {"a.txt"}
        # the commit section and the color/mark legend appear alongside the changes
        assert panel.query_one(CommitPanel).display is True
        assert panel.query_one("#changes-legend", Static).display is True


async def test_unmark_survives_refresh(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        assert panel._selected == {"a.txt"}
        await pilot.press("space")  # explicitly unmark the default-marked file
        assert panel._selected == set()
        (repo / "b.txt").write_text("also edited\n")
        git(repo, "add", "b.txt")  # force a status change so refresh rebuilds
        panel.refresh_status()
        for _ in range(50):
            if len(panel._changes) == 2:
                break
            await pilot.pause(0.05)
        # the new file is auto-marked; the explicit unmark is respected
        assert panel._selected == {"b.txt"}
        await pilot.pause(0.3)  # let the diff panel finish loading the selection


async def test_commit_section_commits_marked_files(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "other.txt").write_text("not committed\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 2)
        # a.txt (M) is auto-marked, other.txt (?) is not
        assert panel._selected == {"a.txt"}
        await pilot.press("c")  # focus the commit message editor
        await pilot.pause(0.1)
        await pilot.press(*"edit-a")
        await pilot.press("ctrl+s")
        for _ in range(50):
            if len(panel._changes) == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "other.txt")]
        assert (await app.git.log(limit=1))[0].subject == "edit-a"
        # the editor clears after a successful commit
        assert panel.query_one(CommitPanel).message == ""


async def test_commit_button_commits_marked_files(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("via button")
        await pilot.pause(0.1)
        commit_panel.query_one("#commit-button", Button).press()
        for _ in range(50):
            if not panel._changes:
                break
            await pilot.pause(0.05)
        assert panel._changes == []
        assert (await app.git.log(limit=1))[0].subject == "via button"
        # nothing left to commit: the section hides again
        assert commit_panel.display is False


async def test_commit_with_everything_unmarked_notifies(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        await pilot.press("space")  # unmark the only file
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("nope")
        commit_panel.query_one("#commit-button", Button).press()
        await pilot.pause(0.5)
        # nothing was committed and the message is kept for a retry
        assert len(panel._changes) == 1
        assert (await app.git.log(limit=1))[0].subject != "nope"
        assert commit_panel.message == "nope"


async def test_commit_empty_message_does_nothing(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        panel.query_one(CommitPanel).query_one("#commit-button", Button).press()
        await pilot.pause(0.5)
        assert len(panel._changes) == 1  # still uncommitted


async def test_generate_button_hidden_without_ai(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # fresh config: AI off
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        assert app.ai_available is False
        assert panel.query_one("#commit-generate", Button).display is False


async def test_generate_shows_progress_strip_while_waiting(repo):
    import asyncio

    from grove.widgets.ai_progress import AIProgress

    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        strip = panel.query_one("#draft-progress", AIProgress)
        assert strip.display is False  # hidden until a request is in flight

        app.ai_available = True
        release = asyncio.Event()

        async def slow_generate(diff: str) -> str:
            await release.wait()
            return "drafted subject"

        app.ai.generate_commit_message = slow_generate
        panel.query_one(CommitPanel).action_generate()
        await pilot.pause(0.2)
        assert strip.display is True  # animated bar shown while the model works

        release.set()
        await pilot.pause(0.3)
        assert strip.display is False  # hidden again once the draft landed
        assert panel.query_one(CommitPanel).message == "drafted subject"


async def test_ai_footer_keys_hidden_without_ai(repo, monkeypatch, tmp_path):
    from textual.widgets._footer import FooterKey

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # fresh config: AI off
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _changes_panel(app, pilot, 1)

        def ai_keys():
            return [
                key for key in app.query(FooterKey)
                if key.action in ("summarize", "generate", "suggest")
            ]

        assert app.ai_available is False
        assert ai_keys() == []
        # simulate the health check succeeding: the keys must appear...
        app.ai_available = True
        app._render_ai_status()
        await pilot.pause(0.4)
        assert ai_keys()
        # ...and vanish again when AI is lost
        app.ai_available = False
        app._render_ai_status()
        await pilot.pause(0.4)
        assert ai_keys() == []


async def test_commit_and_push_opens_push_confirmation(repo):
    from grove.widgets.outgoing_screen import OutgoingScreen

    # a bare origin so the push flow has somewhere to point
    origin = repo.parent / f"{repo.name}-origin.git"
    git(repo, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "config", "push.default", "simple")
    git(repo, "push", "--set-upstream", "origin", "main")
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = await _changes_panel(app, pilot, 1)
        commit_panel = panel.query_one(CommitPanel)
        commit_panel.set_message("commit and push")
        commit_panel.query_one("#commit-push-button", Button).press()
        # commit lands first, then the sanctioned push confirmation appears —
        # the Outgoing preview, since main has an upstream
        for _ in range(50):
            if isinstance(app.screen, OutgoingScreen):
                break
            await pilot.pause(0.05)
        assert isinstance(app.screen, OutgoingScreen)
        assert (await app.git.log(limit=1))[0].subject == "commit and push"
        for _ in range(50):
            if app.screen._commits:
                break
            await pilot.pause(0.05)
        await pilot.press("p")  # the preview itself is the confirmation
        import subprocess

        for _ in range(50):
            remote = subprocess.run(
                ["git", "-C", str(origin), "log", "-1", "--format=%s"],
                capture_output=True,
                text=True,
            ).stdout.strip()
            if remote == "commit and push":
                break
            await pilot.pause(0.1)
        assert remote == "commit and push"


async def test_changes_tab_clean_repo_shows_empty_state(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        assert "0 files" in str(panel.border_title)
        diff_panel = app.query_one(DiffPanel)
        assert diff_panel.current_diff is None
        assert str(diff_panel.border_subtitle) == "on main"
