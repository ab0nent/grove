"""Step 6a — hunk-level commit git layer (`hunk_patch` + `commit_hunks`).

Git-layer tests against real temporary repos (the `git()` helper mutates test
repos directly; `GitService` stays the read-only-plus-sanctioned surface under
test). The core guarantee: partial commits never affect the user's real index
(`git diff --cached` stays empty), and the unselected hunks remain in the
working tree.
"""

import subprocess

import pytest

from grove.git.patch import hunk_patch, split_file_diff
from grove.git.service import GitError, GitService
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
    """A committed 12-line file with two separated working-tree edits."""
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "f.txt").write_text(_BASE)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "f.txt").write_text(_EDITED)
    return tmp_path


# --- hunk_patch (pure) -------------------------------------------------------


def test_hunk_patch_selects_one_hunk(two_hunk_repo):
    raw = _git_out(two_hunk_repo, "diff", "--no-color", "HEAD", "--", "f.txt")
    _, hunks = split_file_diff(raw)
    assert len(hunks) == 2

    patch = hunk_patch(raw, "f.txt", {0})
    assert "line2 CHANGED" in patch
    assert "line11 CHANGED" not in patch
    assert patch.startswith("diff --git")

    # it applies cleanly against the HEAD blob (index == HEAD here)
    subprocess.run(
        ["git", "-C", str(two_hunk_repo), "apply", "--cached", "--check", "-"],
        input=patch,
        check=True,
        capture_output=True,
        text=True,
        env=_ENV,
    )


def test_hunk_patch_no_newline_at_eof_round_trips(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "n.txt").write_text("alpha\nbeta")  # no trailing newline
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    (tmp_path / "n.txt").write_text("alpha\nbeta CHANGED")  # still no trailing newline

    raw = _git_out(tmp_path, "diff", "--no-color", "HEAD", "--", "n.txt")
    assert "\\ No newline at end of file" in raw
    patch = hunk_patch(raw, "n.txt", {0})
    assert "\\ No newline at end of file" in patch
    subprocess.run(
        ["git", "-C", str(tmp_path), "apply", "--cached", "--check", "-"],
        input=patch,
        check=True,
        capture_output=True,
        text=True,
        env=_ENV,
    )


def test_hunk_patch_out_of_range_selects_nothing(two_hunk_repo):
    raw = _git_out(two_hunk_repo, "diff", "--no-color", "HEAD", "--", "f.txt")
    with pytest.raises(ValueError):
        hunk_patch(raw, "f.txt", {5})


# --- commit_hunks (sanctioned mutation) --------------------------------------


async def test_commit_hunks_commits_one_hunk_leaves_the_rest(two_hunk_repo):
    service = GitService(two_hunk_repo)
    await service.commit_hunks({"f.txt": [0]}, [], "commit first edit")

    committed = _git_out(two_hunk_repo, "show", "HEAD:f.txt")
    assert "line2 CHANGED" in committed  # selected hunk landed
    assert "line11 CHANGED" not in committed  # unselected hunk did not

    # the file is still modified in the working tree (the remaining hunk)
    changes = {c.path: c for c in await service.status()}
    assert changes["f.txt"].status == "M"
    remaining = _git_out(two_hunk_repo, "diff", "HEAD", "--", "f.txt")
    assert "line11 CHANGED" in remaining
    assert "line2 CHANGED" not in remaining

    # the user's real index was never affected — nothing staged
    assert _git_out(two_hunk_repo, "diff", "--cached", "--name-only").strip() == ""
    assert _git_out(two_hunk_repo, "status", "--porcelain").strip() == "M f.txt"


async def test_commit_hunks_full_paths_and_selection_together(two_hunk_repo):
    (two_hunk_repo / "new.txt").write_text("brand new\n")  # untracked, whole-file
    service = GitService(two_hunk_repo)
    await service.commit_hunks({"f.txt": [1]}, ["new.txt"], "hunk1 + new file")

    committed_f = _git_out(two_hunk_repo, "show", "HEAD:f.txt")
    assert "line11 CHANGED" in committed_f
    assert "line2 CHANGED" not in committed_f
    assert _git_out(two_hunk_repo, "show", "HEAD:new.txt") == "brand new\n"
    # f.txt keeps its other hunk; nothing left staged
    assert _git_out(two_hunk_repo, "diff", "--cached", "--name-only").strip() == ""


async def test_commit_hunks_refuses_empty_message(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="empty message"):
        await service.commit_hunks({"f.txt": [0]}, [], "   ")


async def test_commit_hunks_refuses_empty_selection(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="empty selection"):
        await service.commit_hunks({}, [], "nothing")


async def test_commit_hunks_refuses_untracked_in_selections(two_hunk_repo):
    (two_hunk_repo / "new.txt").write_text("brand new\n")
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="untracked"):
        await service.commit_hunks({"new.txt": [0]}, [], "bad")


async def test_commit_hunks_refuses_stale_hunk_index(two_hunk_repo):
    service = GitService(two_hunk_repo)
    with pytest.raises(GitError, match="no hunks selected"):
        await service.commit_hunks({"f.txt": [7]}, [], "stale")


async def test_commit_hunks_refuses_conflicted_path(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "c.txt").write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    # leave a file conflicted (U) with *no* pending operation — a stash-apply
    # conflict does exactly that (no MERGE_HEAD/rebase dir), so this exercises
    # commit_hunks' own conflicted-U-path guard directly rather than the
    # pending-operation guard (merge/pick/revert/rebase all trip that earlier)
    (tmp_path / "c.txt").write_text("stashed\n")
    git(tmp_path, "stash", "push")
    (tmp_path / "c.txt").write_text("conflicting\n")
    git(tmp_path, "commit", "-am", "conflicting")
    subprocess.run(
        ["git", "-C", str(tmp_path), "stash", "apply"],
        capture_output=True,
        env=_ENV,
    )
    service = GitService(tmp_path)
    assert any(c.status == "U" for c in await service.status())
    assert await service.pending_operation() is None  # no merge/rebase/etc. in progress
    with pytest.raises(GitError, match="conflicted"):
        await service.commit_hunks({}, ["c.txt"], "bad")
