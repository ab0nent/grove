"""Stash/unstash: the sanctioned stash mutations and their UI flows."""

import pytest
from textual.widgets import DataTable

from grove.app import GroveApp
from grove.git.service import GitError, GitService, ReadOnlyViolation
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.stash_modal import StashModal


def make_dirty(repo):
    (repo / "a.txt").write_text("one\nmore\nedited\n")  # modified (committed: one\nmore\n)
    (repo / "new.txt").write_text("untracked\n")


async def test_stash_push_and_pop_roundtrip(repo):
    service = GitService(repo)
    make_dirty(repo)
    await service.stash_push(message="wip thing")
    assert await service.status() == []
    stashes = await service.stashes()
    assert len(stashes) == 1
    assert "wip thing" in stashes[0].message
    await service.stash_apply(stashes[0], drop=True)
    assert {c.path for c in await service.status()} == {"a.txt", "new.txt"}
    assert await service.stashes() == []


async def test_stash_push_selected_paths_only(repo):
    service = GitService(repo)
    make_dirty(repo)
    await service.stash_push(paths=["a.txt"])
    assert {c.path for c in await service.status()} == {"new.txt"}
    assert len(await service.stashes()) == 1


async def test_stash_apply_keeps_entry(repo):
    service = GitService(repo)
    make_dirty(repo)
    await service.stash_push()
    stashes = await service.stashes()
    await service.stash_apply(stashes[0])
    assert len(await service.stashes()) == 1
    assert {c.path for c in await service.status()} == {"a.txt", "new.txt"}


async def test_stash_restore_files_selective_and_untracked(repo):
    service = GitService(repo)
    make_dirty(repo)
    await service.stash_push()
    stashes = await service.stashes()
    await service.stash_restore_files(stashes[0], ["new.txt"])  # untracked → ^3 fallback
    assert {c.path for c in await service.status()} == {"new.txt"}
    assert (repo / "new.txt").read_text() == "untracked\n"
    await service.stash_restore_files(stashes[0], ["a.txt"])
    assert (repo / "a.txt").read_text() == "one\nmore\nedited\n"
    assert len(await service.stashes()) == 1  # restore never drops the stash


async def test_stash_restore_refuses_to_clobber(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("stashed version\n")
    await service.stash_push()
    (repo / "a.txt").write_text("local edit\n")
    stashes = await service.stashes()
    with pytest.raises(GitError, match="uncommitted"):
        await service.stash_restore_files(stashes[0], ["a.txt"])
    assert (repo / "a.txt").read_text() == "local edit\n"


async def test_stash_drop_deletes_only_the_given_entry(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("first stash\n")
    await service.stash_push(message="older")
    (repo / "a.txt").write_text("second stash\n")
    await service.stash_push(message="newer")
    stashes = await service.stashes()
    assert len(stashes) == 2
    await service.stash_drop(stashes[1])  # drop the older one
    remaining = await service.stashes()
    assert len(remaining) == 1
    assert "newer" in remaining[0].message


async def test_readonly_guard_still_blocks_stash_mutations_via_run(repo):
    service = GitService(repo)
    for args in (("stash", "push"), ("stash", "pop"), ("stash", "drop"), ("restore", ".")):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)


async def _wait_for(pilot, predicate, tries=50):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.05)
    return predicate()


async def test_stash_tab_space_selects_even_from_stash_list(repo):
    """`space` right after opening the tab (stash list focused) must still select:
    it jumps focus into the files pane and marks the cursor file."""
    make_dirty(repo)
    service = GitService(repo)
    await service.stash_push()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("3")
        await pilot.pause(0.5)
        files = app.query_one("#stash-files", DataTable)
        # a.txt (modified) plus new.txt (untracked, from the stash's ^3 parent)
        assert await _wait_for(pilot, lambda: files.row_count == 2)
        assert app.focused.id == "stash-list"

        await pilot.press("space")
        await pilot.pause(0.2)
        assert app.focused is files
        view = app.query_one("StashView")
        assert view._selected_files == {"a.txt"}

        # `u` with the files pane focused restores only the marked file
        await pilot.press("u")
        for _ in range(50):
            if await service.status():
                break
            await pilot.pause(0.05)
        assert {c.path for c in await service.status()} == {"a.txt"}
        assert len(await service.stashes()) == 1  # per-file restore keeps the stash


async def test_stash_files_include_untracked(repo):
    service = GitService(repo)
    make_dirty(repo)
    await service.stash_push()
    stashes = await service.stashes()
    files = await service.stash_files(stashes[0])
    assert [(f.status, f.path) for f in files] == [("M", "a.txt"), ("?", "new.txt")]


async def test_stash_files_without_untracked_parent(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("tracked only\n")
    await service.stash_push()
    stashes = await service.stashes()
    files = await service.stash_files(stashes[0])
    assert [(f.status, f.path) for f in files] == [("M", "a.txt")]


async def test_untracked_stash_file_opens_diff(repo):
    from grove.widgets.diff_screen import CommitDiffScreen

    make_dirty(repo)
    service = GitService(repo)
    await service.stash_push()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("3")
        await pilot.pause(0.5)
        files = app.query_one("#stash-files", DataTable)
        assert await _wait_for(pilot, lambda: files.row_count == 2)
        files.focus()
        await pilot.pause(0.2)
        await pilot.press("down")  # new.txt (?) sorts after a.txt (M)
        await pilot.press("d")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, CommitDiffScreen))
        assert app.screen.change.path == "new.txt"
        assert app.screen.commit.parents == ()  # ^3 is parentless → whole file added


async def test_stash_files_click_vs_double_click_and_d(repo):
    """Single click on a stash file only moves the cursor; double click or `d`
    opens the diff modal."""
    from grove.widgets.compare_screen import RangeDiffScreen

    make_dirty(repo)
    service = GitService(repo)
    await service.stash_push()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("3")
        await pilot.pause(0.5)
        files = app.query_one("#stash-files", DataTable)
        assert await _wait_for(pilot, lambda: files.row_count == 2)

        await pilot.click(files, offset=(2, 0))
        await pilot.pause(0.3)
        assert not isinstance(app.screen, RangeDiffScreen)  # single click: no modal

        await pilot.click(files, offset=(2, 0), times=2)
        assert await _wait_for(pilot, lambda: isinstance(app.screen, RangeDiffScreen))
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, RangeDiffScreen)

        # `d` opens the diff even with the stash list focused
        app.query_one("#stash-list", DataTable).focus()
        await pilot.pause(0.2)
        await pilot.press("d")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, RangeDiffScreen))


async def test_stash_selected_then_unstash_end_to_end(repo):
    make_dirty(repo)
    service = GitService(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.5)
        table = app.query_one(ChangesListPanel).query_one(DataTable)
        assert await _wait_for(pilot, lambda: table.row_count == 2)

        # a.txt (tracked) is marked by default, new.txt (untracked) is not —
        # so the stash takes a.txt only; stash it through the modal (no message)
        await pilot.press("s")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, StashModal))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: table.row_count == 1)
        assert {c.path for c in await service.status()} == {"new.txt"}
        assert len(await service.stashes()) == 1

        # Stash tab: `u` on the stash list applies the whole stash back
        await pilot.press("3")
        stash_table = app.query_one("#stash-list", DataTable)
        assert await _wait_for(pilot, lambda: stash_table.row_count == 1)
        await pilot.press("u")
        for _ in range(50):
            if {c.path for c in await service.status()} == {"a.txt", "new.txt"}:
                break
            await pilot.pause(0.05)
        assert {c.path for c in await service.status()} == {"a.txt", "new.txt"}
        assert len(await service.stashes()) == 1  # apply keeps the stash


async def test_stash_delete_confirms_and_cancels(repo):
    """`x` opens a confirmation modal: escape keeps the stash, enter drops it."""
    make_dirty(repo)
    service = GitService(repo)
    await service.stash_push(message="doomed")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("3")
        stash_table = app.query_one("#stash-list", DataTable)
        assert await _wait_for(pilot, lambda: stash_table.row_count == 1)

        # cancel: the stash survives
        await pilot.press("x")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, ConfirmModal)
        assert len(await service.stashes()) == 1

        # confirm: the stash is deleted and the list empties
        await pilot.press("x")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: stash_table.row_count == 0)
        assert await service.stashes() == []


async def test_stash_modal_ai_generate_drafts_message(repo):
    """ctrl+g in the stash modal drafts a message from the diff of the files being
    stashed; the user still confirms, and escape cancels without stashing."""
    from textual.widgets import Input

    make_dirty(repo)
    service = GitService(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        table = app.query_one(ChangesListPanel).query_one(DataTable)
        assert await _wait_for(pilot, lambda: table.row_count == 2)

        app.ai_available = True

        async def summarize(diff: str) -> str:
            assert "edited" in diff  # the diff of the files about to be stashed
            return "Edits a.txt and adds new.txt."

        app.ai.summarize_changes = summarize
        await pilot.press("s")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, StashModal))
        modal = app.screen
        await pilot.press("ctrl+g")
        assert await _wait_for(pilot, lambda: modal.query_one(Input).value != "")
        assert modal.query_one(Input).value == "Edits a.txt and adds new.txt."

        await pilot.press("escape")  # drafted only — cancel stashes nothing
        await pilot.pause(0.2)
        assert await service.stashes() == []
