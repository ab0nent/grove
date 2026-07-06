"""Conflict reporting: merge/rebase/pull/cherry-pick/revert abort and raise
``ConflictError`` naming the conflicting files, and the UI shows a read-only
report modal instead of a bare toast."""

import pytest
from textual.widgets import Static, Tree

from grove.app import GroveApp
from grove.git.service import ConflictError, GitError, GitService
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.conflict_modal import ConflictReportModal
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
