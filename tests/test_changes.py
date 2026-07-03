"""M3: working-tree status, diff parsing, and the Local Changes tab."""

from textual.widgets import DataTable, RichLog, TabbedContent

from grove.app import GroveApp
from grove.git.diff import parse_diff
from grove.git.service import GitService
from grove.git.status import parse_status
from grove.widgets.changes_list import ChangesListPanel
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


async def test_commit_key_commits_marked_file(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "other.txt").write_text("not committed\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 2:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [
            ("M", "a.txt"),
            ("?", "other.txt"),
        ]

        await pilot.press("space")  # mark a.txt (cursor starts on it)
        await pilot.press("c")  # commit modal
        await pilot.pause(0.3)
        await pilot.press(*"edit-a")  # type the message into the modal's input
        await pilot.press("enter")
        for _ in range(50):
            if len(panel._changes) == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "other.txt")]
        commits = await app.git.log(limit=1)
        assert commits[0].subject == "edit-a"


async def test_commit_key_without_marks_skips_untracked(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "other.txt").write_text("never added\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        panel = app.query_one(ChangesListPanel)
        table = panel.query_one(DataTable)
        for _ in range(50):
            if table.row_count == 2:
                break
            await pilot.pause(0.05)

        await pilot.press("c")  # nothing marked: commit-all must leave '?' files alone
        await pilot.pause(0.3)
        await pilot.press(*"edit-a")
        await pilot.press("enter")
        for _ in range(50):
            if len(panel._changes) == 1:
                break
            await pilot.pause(0.05)
        assert [(c.status, c.path) for c in panel._changes] == [("?", "other.txt")]
        assert (await app.git.log(limit=1))[0].subject == "edit-a"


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
