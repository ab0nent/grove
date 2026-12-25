"""Conflict reporting: merge/rebase/pull/cherry-pick/revert abort and raise
``ConflictError`` naming the conflicting files, and the UI shows a read-only
report modal instead of a bare toast."""

import pytest
from textual.widgets import Button, DataTable, Static, TabbedContent, Tree

from grove.app import GroveApp
from grove.git.service import ConflictError, GitError, GitService
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.conflict_banner import ConflictBanner
from grove.widgets.conflict_modal import ConflictReportModal
from grove.widgets.resolve_modal import ResolveModal
from tests.conftest import git
from tests.test_app import find_node, reveal
from tests.test_branch_ops import _wait_for, commit_file
from tests.test_sync_ops import make_origin, rev


def make_merge_conflict(repo, branch="conflict-topic"):
    """A branch and main editing the same line of a.txt differently."""
    git(repo, "checkout", "-b", branch)
    commit_file(repo, "a.txt", "topic version\n", "topic edit")
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")


# --- git layer: each op aborts and raises ConflictError ---


async def test_merge_conflict_raises_conflict_error(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError) as exc:
        await service.merge_branch("conflict-topic")
    assert "a.txt" in exc.value.paths
    assert exc.value.operation == "merge"
    assert exc.value.target == "conflict-topic"
    assert exc.value.pending is False  # default: aborted, not left mid-merge
    assert isinstance(exc.value, GitError)  # still a GitError for existing handlers
    # aborted outright: HEAD unmoved, clean tree, no MERGE_HEAD left behind
    assert rev(repo) == before
    assert await service.status() == []
    assert not (repo / ".git" / "MERGE_HEAD").exists()


async def test_rebase_conflict_raises_conflict_error(repo):
    make_merge_conflict(repo, "rb-topic")
    git(repo, "checkout", "rb-topic")
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError) as exc:
        await service.rebase_branch("main")
    assert "a.txt" in exc.value.paths
    assert exc.value.operation == "rebase"
    assert exc.value.target == "main"
    assert rev(repo) == before
    assert await service.status() == []
    assert not (repo / ".git" / "rebase-merge").exists()
    assert not (repo / ".git" / "rebase-apply").exists()


async def test_pull_conflict_raises_conflict_error(repo):
    make_origin(repo)
    commit_file(repo, "a.txt", "remote version\n", "remote edit")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    commit_file(repo, "a.txt", "local version\n", "local edit")
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError) as exc:
        await service.pull()
    assert "a.txt" in exc.value.paths
    assert exc.value.operation == "pull"
    assert exc.value.target == ""
    assert rev(repo) == before
    assert await service.status() == []
    assert not (repo / ".git" / "MERGE_HEAD").exists()


async def test_cherry_pick_conflict_raises_conflict_error(repo):
    git(repo, "checkout", "-b", "pick-src")
    commit_file(repo, "a.txt", "picked version\n", "pick source edit")
    src_sha = rev(repo)
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError) as exc:
        await service.cherry_pick(src_sha)
    assert "a.txt" in exc.value.paths
    assert exc.value.operation == "cherry-pick"
    assert rev(repo) == before
    assert await service.status() == []
    assert not (repo / ".git" / "CHERRY_PICK_HEAD").exists()


async def test_revert_conflict_raises_conflict_error(repo):
    commit_file(repo, "a.txt", "second\n", "second edit")
    target_sha = rev(repo)
    commit_file(repo, "a.txt", "third\n", "third edit")  # same line moves again
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError) as exc:
        await service.revert_commit(target_sha)
    assert "a.txt" in exc.value.paths
    assert exc.value.operation == "revert"
    assert rev(repo) == before
    assert await service.status() == []
    assert not (repo / ".git" / "REVERT_HEAD").exists()


async def test_clean_merge_still_raises_plain_git_error(repo):
    """A merge that fails for a non-conflict reason keeps the plain GitError path."""
    git(repo, "checkout", "-b", "clobber-topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    (repo / "t.txt").write_text("local\n")  # untracked file the merge would clobber
    service = GitService(repo)
    with pytest.raises(GitError) as exc:
        await service.merge_branch("clobber-topic")
    assert not isinstance(exc.value, ConflictError)


# --- 11a: keep-conflicts (stay mid-operation) + resolve primitives ---


async def test_merge_keep_conflicts_leaves_repo_pending(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError) as exc:
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    assert exc.value.pending is True
    assert "a.txt" in exc.value.paths
    # the abort was skipped: repo is legitimately mid-merge
    assert (repo / ".git" / "MERGE_HEAD").exists()
    assert await service.merge_in_progress() is True
    assert any(c.status == "U" for c in await service.status())


async def test_resolve_ours_keeps_current_branch_side(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    await service.resolve_ours(["a.txt"])
    # "ours" during a merge is the current branch (main)
    assert (repo / "a.txt").read_text() == "main version\n"
    assert not any(c.status == "U" for c in await service.status())


async def test_resolve_theirs_keeps_incoming_side(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    await service.resolve_theirs(["a.txt"])
    assert (repo / "a.txt").read_text() == "topic version\n"
    assert not any(c.status == "U" for c in await service.status())


async def test_mark_resolved_clears_conflict_after_manual_edit(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    (repo / "a.txt").write_text("merged by hand\n")
    await service.mark_resolved(["a.txt"])
    assert not any(c.status == "U" for c in await service.status())
    assert (repo / "a.txt").read_text() == "merged by hand\n"


async def test_resolve_methods_refuse_non_conflicted_paths(repo):
    """The resolution primitives can never touch a non-conflicted path."""
    service = GitService(repo)  # clean repo, nothing conflicted
    for call in (service.resolve_ours, service.resolve_theirs, service.mark_resolved):
        with pytest.raises(GitError) as exc:
            await call(["a.txt"])
        assert "not conflicted" in exc.value.stderr


async def test_in_progress_detectors_false_when_clean(repo):
    service = GitService(repo)
    assert await service.merge_in_progress() is False
    assert await service.cherry_pick_in_progress() is False
    assert await service.revert_in_progress() is False
    assert await service.rebase_in_progress() is False


async def test_cherry_pick_keep_conflicts_leaves_pending(repo):
    git(repo, "checkout", "-b", "pick-src")
    commit_file(repo, "a.txt", "picked version\n", "pick source edit")
    src_sha = rev(repo)
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")
    service = GitService(repo)
    with pytest.raises(ConflictError) as exc:
        await service.cherry_pick(src_sha, keep_conflicts=True)
    assert exc.value.pending is True
    assert await service.cherry_pick_in_progress() is True
    # "theirs" in a cherry-pick is the picked commit's content
    await service.resolve_theirs(["a.txt"])
    assert (repo / "a.txt").read_text() == "picked version\n"


async def test_revert_keep_conflicts_leaves_pending(repo):
    commit_file(repo, "a.txt", "second\n", "second edit")
    target_sha = rev(repo)
    commit_file(repo, "a.txt", "third\n", "third edit")  # same line moves again
    service = GitService(repo)
    with pytest.raises(ConflictError) as exc:
        await service.revert_commit(target_sha, keep_conflicts=True)
    assert exc.value.pending is True
    assert await service.revert_in_progress() is True


async def test_pull_keep_conflicts_leaves_pending(repo):
    make_origin(repo)
    commit_file(repo, "a.txt", "remote version\n", "remote edit")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    commit_file(repo, "a.txt", "local version\n", "local edit")
    service = GitService(repo)
    with pytest.raises(ConflictError) as exc:
        await service.pull(keep_conflicts=True)
    assert exc.value.pending is True
    assert await service.merge_in_progress() is True


# --- 11b: continue / abort lifecycle + commit guard ---


async def test_merge_continue_completes_after_resolution(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    await service.resolve_ours(["a.txt"])
    await service.merge_continue()
    assert await service.pending_operation() is None
    assert await service.status() == []
    # a real merge commit landed — it has a second parent
    assert rev(repo, "HEAD^2")  # would be empty/raise for a non-merge
    assert (repo / "a.txt").read_text() == "main version\n"


async def test_merge_abort_restores_pre_merge_state(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    await service.merge_abort()
    assert await service.pending_operation() is None
    assert rev(repo) == before
    assert await service.status() == []


async def test_merge_continue_refused_while_conflicts_remain(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    # no resolution yet — git refuses to conclude the merge
    with pytest.raises(GitError):
        await service.merge_continue()
    assert await service.merge_in_progress() is True  # still pending


async def test_cherry_pick_continue_and_abort(repo):
    git(repo, "checkout", "-b", "pick-src")
    commit_file(repo, "a.txt", "picked version\n", "pick source edit")
    src_sha = rev(repo)
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")
    service = GitService(repo)
    before = rev(repo)
    # abort path
    with pytest.raises(ConflictError):
        await service.cherry_pick(src_sha, keep_conflicts=True)
    await service.cherry_pick_abort()
    assert await service.pending_operation() is None
    assert rev(repo) == before
    # continue path
    with pytest.raises(ConflictError):
        await service.cherry_pick(src_sha, keep_conflicts=True)
    await service.resolve_theirs(["a.txt"])
    await service.cherry_pick_continue()
    assert await service.pending_operation() is None
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "picked version\n"
    assert rev(repo) != before  # a new commit landed


async def test_revert_continue_and_abort(repo):
    commit_file(repo, "a.txt", "second\n", "second edit")
    target_sha = rev(repo)
    commit_file(repo, "a.txt", "third\n", "third edit")
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError):
        await service.revert_commit(target_sha, keep_conflicts=True)
    await service.revert_abort()
    assert await service.pending_operation() is None
    assert rev(repo) == before
    with pytest.raises(ConflictError):
        await service.revert_commit(target_sha, keep_conflicts=True)
    # resolve by hand to content distinct from HEAD, so the revert isn't empty
    (repo / "a.txt").write_text("reverted by hand\n")
    await service.mark_resolved(["a.txt"])
    await service.revert_continue()
    assert await service.pending_operation() is None
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "reverted by hand\n"
    assert rev(repo) != before


async def test_commit_refused_during_pending_operation(repo):
    make_merge_conflict(repo)
    (repo / "other.txt").write_text("unrelated\n")  # a non-conflicted change
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    with pytest.raises(GitError) as exc:
        await service.commit_changes(["other.txt"], "should be refused")
    assert "pending merge" in exc.value.stderr
    # commit_hunks is guarded the same way
    with pytest.raises(GitError) as exc2:
        await service.commit_hunks({}, ["other.txt"], "should be refused")
    assert "pending merge" in exc2.value.stderr


# --- 11c: rebase keep-conflicts + continue/abort ---


async def test_rebase_keep_conflicts_leaves_repo_pending(repo):
    make_merge_conflict(repo, "rb-topic")
    git(repo, "checkout", "rb-topic")
    service = GitService(repo)
    with pytest.raises(ConflictError) as exc:
        await service.rebase_branch("main", keep_conflicts=True)
    assert exc.value.pending is True
    assert exc.value.operation == "rebase"
    assert "a.txt" in exc.value.paths
    assert await service.rebase_in_progress() is True
    assert await service.pending_operation() == "rebase"
    assert any(c.status == "U" for c in await service.status())


async def test_rebase_continue_and_abort(repo):
    make_merge_conflict(repo, "rb-topic")
    git(repo, "checkout", "rb-topic")
    service = GitService(repo)
    before = rev(repo)
    # abort path restores the pre-rebase HEAD exactly
    with pytest.raises(ConflictError):
        await service.rebase_branch("main", keep_conflicts=True)
    await service.rebase_abort()
    assert await service.pending_operation() is None
    assert rev(repo) == before
    assert await service.status() == []
    # continue path: resolve by hand, then finish
    with pytest.raises(ConflictError):
        await service.rebase_branch("main", keep_conflicts=True)
    (repo / "a.txt").write_text("rebased by hand\n")
    await service.mark_resolved(["a.txt"])
    await service.rebase_continue()
    assert await service.pending_operation() is None
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "rebased by hand\n"
    assert rev(repo) != before  # rb-topic's commit replayed onto main


async def test_rebase_continue_stops_at_next_conflict(repo):
    """A multi-commit run keeps the repo mid-rebase after the first continue
    when the next replayed commit conflicts too."""
    commit_file(repo, "a.txt", "main version\n", "main edit")  # on main
    git(repo, "checkout", "-b", "rb-multi", "HEAD~1")
    commit_file(repo, "a.txt", "topic one\n", "topic c1")
    commit_file(repo, "a.txt", "topic two\n", "topic c2")
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.rebase_branch("main", keep_conflicts=True)
    # resolve the first stopped commit and continue → stops again at the second
    (repo / "a.txt").write_text("resolved one\n")
    await service.mark_resolved(["a.txt"])
    with pytest.raises(GitError):
        await service.rebase_continue()
    assert await service.pending_operation() == "rebase"  # still mid-rebase
    # resolve the second and finish
    (repo / "a.txt").write_text("resolved two\n")
    await service.mark_resolved(["a.txt"])
    await service.rebase_continue()
    assert await service.pending_operation() is None
    assert await service.status() == []


async def test_commit_refused_during_pending_rebase(repo):
    make_merge_conflict(repo, "rb-topic")
    git(repo, "checkout", "rb-topic")
    (repo / "other.txt").write_text("unrelated\n")
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.rebase_branch("main", keep_conflicts=True)
    with pytest.raises(GitError) as exc:
        await service.commit_changes(["other.txt"], "should be refused")
    assert "pending rebase" in exc.value.stderr


# --- UI: the conflict report modal ---


async def test_merge_conflict_shows_report_modal(repo):
    make_merge_conflict(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "conflict-topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "conflict-topic"))
        tree.focus()
        await pilot.press("M")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConflictReportModal))
        body = app.screen.query_one("#conflict-body Static", Static)
        rendered = body.render().plain
        assert "a.txt" in rendered
        assert "git merge conflict-topic" in rendered
        await pilot.press("escape")
        assert await _wait_for(pilot, lambda: not isinstance(app.screen, ConflictReportModal))
    # repo left clean by the abort
    assert not (repo / ".git" / "MERGE_HEAD").exists()


# --- 11b UI: resolve lifecycle end-to-end ---


async def test_conflict_report_resolve_leaves_pending_and_switches(repo):
    """Pressing r on the report re-runs keeping the conflicts and lands the
    user on Local Changes, mid-merge."""
    make_merge_conflict(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")  # Log tab hosts the branch tree
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "conflict-topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "conflict-topic"))
        tree.focus()
        await pilot.press("M")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")  # confirm the merge
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConflictReportModal))
        assert app.screen.resolvable is True  # merge supports in-app resolution
        await pilot.press("r")  # resolve in Grove
        # the merge is re-run keeping the conflict: repo is mid-merge, and the
        # user is taken to Local Changes with the banner up
        assert await _wait_for(pilot, lambda: (repo / ".git" / "MERGE_HEAD").exists())
        assert await _wait_for(
            pilot, lambda: app.query_one(TabbedContent).active == "tab-local-changes"
        )
        assert await _wait_for(pilot, lambda: app.query_one(ConflictBanner).display)


async def test_resolve_file_then_continue_completes_merge(repo):
    """A kept-conflict merge: resolve the file (accept ours) via the picker,
    then Continue concludes the merge."""
    make_merge_conflict(repo)
    service = GitService(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    assert (repo / ".git" / "MERGE_HEAD").exists()  # mid-merge before the app starts
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")  # Local Changes
        banner = app.query_one(ConflictBanner)
        assert await _wait_for(pilot, lambda: banner.display)
        cont = banner.query_one("#conflict-continue", Button)
        assert await _wait_for(pilot, lambda: cont.disabled)  # a.txt still conflicted
        # resolve a.txt: cursor is on it (the only change); r opens the picker
        table = app.query_one(ChangesListPanel).query_one(DataTable)
        table.focus()
        await pilot.pause(0.1)
        await pilot.press("r")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ResolveModal))
        await pilot.press("enter")  # first option: accept ours
        # the conflict is gone → the banner recounts and Continue enables
        assert await _wait_for(pilot, lambda: not cont.disabled)
        await pilot.click("#conflict-continue")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")  # confirm Continue
        assert await _wait_for(pilot, lambda: not (repo / ".git" / "MERGE_HEAD").exists())
    assert await service.pending_operation() is None
    assert (repo / "a.txt").read_text() == "main version\n"  # our side kept


async def test_banner_buttons_show_their_labels(repo):
    """The one-row banner must draw the button text, not just their borders."""
    make_merge_conflict(repo)
    with pytest.raises(ConflictError):
        await GitService(repo).merge_branch("conflict-topic", keep_conflicts=True)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        banner = app.query_one(ConflictBanner)
        assert await _wait_for(pilot, lambda: banner.display)
        await pilot.pause(0.1)
        for button_id, label in (("#conflict-continue", "Continue"), ("#conflict-abort", "Abort")):
            button = banner.query_one(button_id, Button)
            assert button.region.height == 1
            assert label in button.render_line(0).text


async def test_banner_abort_restores_state(repo):
    make_merge_conflict(repo)
    service = GitService(repo)
    before = rev(repo)
    with pytest.raises(ConflictError):
        await service.merge_branch("conflict-topic", keep_conflicts=True)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        banner = app.query_one(ConflictBanner)
        assert await _wait_for(pilot, lambda: banner.display)
        await pilot.click("#conflict-abort")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")  # confirm Abort
        assert await _wait_for(pilot, lambda: not (repo / ".git" / "MERGE_HEAD").exists())
        assert await _wait_for(pilot, lambda: not banner.display)
    assert rev(repo) == before


async def test_rebase_conflict_resolve_and_continue(repo):
    """End-to-end rebase: report offers Resolve (r) → repo left mid-rebase on
    Local Changes with the rebase banner → resolve the file → Continue finishes."""
    make_merge_conflict(repo, "rb-topic")
    git(repo, "checkout", "rb-topic")  # rebase the current branch onto main
    service = GitService(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")  # Log tab hosts the branch tree
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "main") is not None)
        await reveal(pilot, tree, find_node(tree.root, "main"))
        tree.focus()
        await pilot.press("r")  # rebase onto the selected branch
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")  # confirm the rebase
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConflictReportModal))
        assert app.screen.resolvable is True  # rebase now supports in-app resolution
        await pilot.press("r")  # resolve in Grove
        # the rebase is re-run keeping the conflict: repo is mid-rebase, and the
        # user lands on Local Changes with the rebase banner up
        assert await _wait_for(pilot, lambda: (repo / ".git" / "rebase-merge").is_dir())
        assert await _wait_for(
            pilot, lambda: app.query_one(TabbedContent).active == "tab-local-changes"
        )
        banner = app.query_one(ConflictBanner)
        assert await _wait_for(pilot, lambda: banner.display)
        assert "Rebase in progress" in banner.query_one(
            "#conflict-banner-text", Static
        ).render().plain
        # resolve a.txt (accept theirs — the replayed commit's side, distinct
        # from main so the commit isn't empty) then Continue finishes the rebase
        cont = banner.query_one("#conflict-continue", Button)
        assert await _wait_for(pilot, lambda: cont.disabled)
        table = app.query_one(ChangesListPanel).query_one(DataTable)
        table.focus()
        await pilot.pause(0.1)
        await pilot.press("r")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ResolveModal))
        await pilot.press("down")  # highlight "theirs"
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: not cont.disabled)
        await pilot.click("#conflict-continue")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")  # confirm Continue
        assert await _wait_for(pilot, lambda: not (repo / ".git" / "rebase-merge").is_dir())
    assert await service.pending_operation() is None
    assert (repo / "a.txt").read_text() == "topic version\n"  # theirs kept
