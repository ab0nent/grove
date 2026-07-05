"""Stash tab and ahead/behind badges."""

import pytest
from textual.widgets import DataTable, Static, Tree

from grove.app import GroveApp
from grove.git.refs import parse_refs
from grove.git.service import GitService, ReadOnlyViolation
from grove.git.stash import parse_stash_list
from grove.views.stash_view import StashView
from grove.widgets.compare_screen import RangeDiffScreen
from tests.conftest import git

H = "b" * 40


def test_parse_stash_list():
    output = "\x00".join(
        [
            f"stash@{{0}}\x01{H}\x012025-07-03T01:46:40+03:00\x01WIP on main: abc123 fix thing",
            f"stash@{{1}}\x01{H}\x012025-07-01T22:00:00+03:00\x01On feature/x: named stash",
            "",
        ]
    )
    entries = parse_stash_list(output)
    assert len(entries) == 2
    assert entries[0].ref == "stash@{0}"
    assert entries[0].branch == "main"
    assert entries[1].branch == "feature/x"
    assert parse_stash_list("") == []


def test_parse_refs_track_field():
    lines = "\n".join(
        [
            f"refs/heads/main\tmain\t{H}\t*\t[ahead 2, behind 5]\torigin/main",
            f"refs/heads/clean\tclean\t{H}\t\t\torigin/clean",
            f"refs/heads/ahead\tahead\t{H}\t\t[ahead 1]\torigin/ahead",
            f"refs/heads/dead\tdead\t{H}\t\t[gone]\torigin/dead",
            f"refs/heads/local\tlocal\t{H}\t\t\t",
        ]
    )
    refs = {r.name: r for r in parse_refs(lines)}
    assert (refs["main"].ahead, refs["main"].behind) == (2, 5)
    assert refs["main"].upstream == "origin/main"
    assert (refs["clean"].ahead, refs["clean"].behind) == (0, 0)
    assert refs["ahead"].ahead == 1 and refs["ahead"].behind == 0
    assert refs["dead"].upstream_gone
    assert refs["local"].upstream is None


async def test_stash_push_is_blocked_but_list_allowed(repo):
    service = GitService(repo)
    with pytest.raises(ReadOnlyViolation):
        await service._run("stash", "push")
    with pytest.raises(ReadOnlyViolation):
        await service._run("stash")
    assert await service.stashes() == []


def make_stashes(repo):
    (repo / "a.txt").write_text("stashed change\n")
    git(repo, "stash", "push", "-m", "first stash")
    (repo / "b.txt").write_text("second change\n")
    git(repo, "stash", "push", "-m", "second stash")


async def test_service_stashes_and_files(repo):
    make_stashes(repo)
    service = GitService(repo)
    stashes = await service.stashes()
    assert len(stashes) == 2
    assert "second stash" in stashes[0].message  # newest first
    assert stashes[0].branch == "main"
    files = await service.stash_files(stashes[0])
    assert [(f.status, f.path) for f in files] == [("M", "b.txt")]


async def test_service_refs_ahead_behind(repo, tmp_path_factory):
    remote = tmp_path_factory.mktemp("remote")
    git(remote, "init", "--bare")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-u", "origin", "main")
    (repo / "z.txt").write_text("z\n")
    git(repo, "add", "z.txt")
    git(repo, "commit", "-m", "local only")

    refs = {r.name: r for r in await GitService(repo).refs()}
    assert refs["main"].ahead == 1
    assert refs["main"].behind == 0
    assert "origin/main" in refs


async def test_refs_fall_back_to_same_named_origin_branch(repo, tmp_path_factory):
    """Branches pushed without -u have no upstream config; counts must still
    appear vs origin/<name> (JetBrains behavior)."""
    remote = tmp_path_factory.mktemp("remote")
    git(remote, "init", "--bare")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "origin", "main")  # note: no -u, so no upstream configured
    (repo / "z.txt").write_text("z\n")
    git(repo, "add", "z.txt")
    git(repo, "commit", "-m", "local only")

    refs = {r.name: r for r in await GitService(repo).refs()}
    assert refs["main"].upstream is None
    assert refs["main"].ahead == 1
    assert refs["main"].behind == 0
    # feature/x has no origin counterpart: untouched
    assert refs["feature/x"].ahead == 0


async def test_stash_tab_end_to_end(repo):
    make_stashes(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(170, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("5")
        await pilot.pause(0.5)

        view = app.query_one(StashView)
        stash_list = view.query_one("#stash-list", DataTable)
        files = view.query_one("#stash-files", DataTable)
        for _ in range(60):
            if stash_list.row_count == 2 and files.row_count:
                break
            await pilot.pause(0.05)
        assert stash_list.row_count == 2
        assert "b.txt" in str(files.get_row_at(0)[0])  # newest stash's file

        # moving the stash cursor switches the files pane
        stash_list.focus()
        await pilot.press("down")
        await pilot.pause(0.4)
        assert "a.txt" in str(files.get_row_at(0)[0])

        # Enter on a file opens the stash diff
        files.focus()
        await pilot.press("enter")
        await pilot.pause(0.5)
        assert isinstance(app.screen, RangeDiffScreen)
        assert "a.txt" in str(app.screen.query_one("#range-diff-modal").border_title)
        await pilot.press("escape")
        await pilot.pause(0.2)


async def test_stash_tab_empty_state(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("5")
        await pilot.pause(0.5)
        header = app.query_one("#stash-files-header", Static)
        assert "No stashes" in str(header.render())


async def test_branch_badges_in_tree(repo, tmp_path_factory):
    remote = tmp_path_factory.mktemp("remote")
    git(remote, "init", "--bare")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-u", "origin", "main")
    (repo / "z.txt").write_text("z\n")
    git(repo, "add", "z.txt")
    git(repo, "commit", "-m", "local only")

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.8)
        tree = app.query_one("#branch-tree", Tree)
        labels = []

        def walk(node):
            labels.append(str(node.label))
            for child in node.children:
                walk(child)

        walk(tree.root)
        assert any("main" in label and "↑1" in label for label in labels)
