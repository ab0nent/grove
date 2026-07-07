"""Integration tests against a real temporary git repository (fixture in conftest.py)."""

import asyncio

import pytest

from grove.git.service import GitError, GitService, ReadOnlyViolation
from tests.conftest import git


async def test_log_returns_topo_ordered_commits(repo):
    commits = await GitService(repo).log()
    assert len(commits) == 4
    assert commits[0].subject == "merge feature/x"
    assert commits[0].is_merge
    assert commits[-1].subject == "initial"
    assert commits[-1].parents == ()
    assert "HEAD" in commits[0].refs


async def test_log_chunking(repo):
    service = GitService(repo)
    first = await service.log(limit=2, skip=0)
    second = await service.log(limit=2, skip=2)
    assert len(first) == 2 and len(second) == 2
    assert {c.sha for c in first}.isdisjoint({c.sha for c in second})


async def test_refs(repo):
    refs = await GitService(repo).refs()
    by_name = {r.name: r for r in refs}
    assert by_name["main"].kind == "local"
    assert by_name["main"].is_head
    assert by_name["feature/x"].kind == "local"
    assert by_name["v0.1"].kind == "tag"


async def test_commit_files_and_message(repo):
    service = GitService(repo)
    commits = await service.log()
    root = commits[-1]
    files = await service.commit_files(root)
    assert [(f.status, f.path) for f in files] == [("A", "a.txt")]
    merge = commits[0]
    merge_files = await service.commit_files(merge)  # vs first parent
    assert [(f.status, f.path) for f in merge_files] == [("A", "b.txt")]
    assert await service.commit_message(root.sha) == "initial"


async def test_commit_messages_batch_keeps_order(repo):
    service = GitService(repo)
    git(repo, "commit", "--allow-empty", "-m", "with body\n\nmore detail")
    commits = await service.log()
    by_subject = {c.subject: c.sha for c in commits}
    # deliberately non-chronological: the one batched call must keep argument order
    shas = [by_subject[s] for s in ("edit a", "with body", "initial")]
    assert await service.commit_messages(shas) == [
        "edit a",
        "with body\n\nmore detail",
        "initial",
    ]
    assert await service.commit_messages([]) == []


async def test_current_branch_named_detached_and_unborn(repo, tmp_path_factory):
    service = GitService(repo)
    assert await service.current_branch() == "main"

    git(repo, "checkout", "--detach")
    detached = await service.current_branch()
    assert detached.endswith(" (detached)")
    git(repo, "checkout", "main")

    unborn = tmp_path_factory.mktemp("unborn")
    git(unborn, "init", "-b", "fresh")
    assert await GitService(unborn).current_branch() == "fresh"


async def test_git_error_on_bad_ref(repo):
    with pytest.raises(GitError):
        await GitService(repo).log("no-such-ref")


async def test_log_refuses_option_like_ref_name(repo, tmp_path):
    """A ref name that looks like a git option (e.g. a branch named
    ``--output=<file>``, which ``git update-ref`` allows even though ``git
    branch`` refuses it) must never be parsed as an option. Without the
    ``--end-of-options`` guard, ``git log`` would honor ``--output`` and write
    an arbitrary file — an integrity break reachable just by browsing the Log
    tab of a cloned repo."""
    target = tmp_path / "pwned.txt"
    assert not target.exists()
    malicious = f"--output={target}"
    git(repo, "update-ref", f"refs/heads/{malicious}", "HEAD")
    service = GitService(repo)
    # Grove sees the crafted branch by its short name, exactly as the tree does.
    assert malicious in {r.name for r in await service.refs()}
    # Previewing/filtering that ref must be treated as a *revision*, never as an
    # option: it resolves to the branch we created (pointing at HEAD), so the
    # log succeeds and reads that history — and, critically, git never honors
    # the injected --output, so no file is written. Drop the --end-of-options
    # guard and git log writes `target` instead.
    commits = await service.log(malicious)
    assert commits and commits[0].sha == (await service.log("HEAD"))[0].sha
    assert not target.exists(), "git log honored an injected --output option"


async def test_diff_range_refuses_option_like_ref_name(repo, tmp_path):
    """The same argument-injection guard on the compare-screen diff readers:
    ``git diff`` also honors ``--output``."""
    target = tmp_path / "pwned-diff.txt"
    malicious = f"--output={target}"
    git(repo, "update-ref", f"refs/heads/{malicious}", "HEAD")
    service = GitService(repo)
    # Treated as a revision range (base...target), not an option — the reads
    # succeed and, whatever they return, no file is written.
    await service.diff_range_files(malicious, "main")
    await service.diff_range(malicious, "main", "a.txt")
    assert not target.exists()
    # the value also can't leak in via the "<base>...<target>" concatenation
    assert not (tmp_path / "pwned-diff.txt...main").exists()


async def test_ignore_files_refuses_newline_in_name(repo):
    """A filename containing a newline can't be represented as a single
    .gitignore line; writing it verbatim would inject an extra ignore rule.
    Refuse it instead of corrupting the file."""
    weird = "evil\n*.py"  # would add a spurious "*.py" ignore line
    (repo / weird).write_text("x\n")
    with pytest.raises(GitError, match="newline"):
        await GitService(repo).ignore_files([weird])
    assert not (repo / ".gitignore").exists()


async def test_readonly_guard_blocks_mutating_commands(repo):
    service = GitService(repo)
    for args in (
        ("commit", "-m", "x"),
        ("checkout", "main"),
        ("switch", "main"),  # switch is sanctioned only via switch_branch, never via _run
        ("add", "."),
        ("stash",),
        ("branch", "-d", "feature/x"),  # branch allowed only in --contains form
    ):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)
    assert await service.branches_containing("HEAD")  # --contains form still works


async def test_track_files_adds_untracked(repo):
    (repo / "new.txt").write_text("hello\n")
    service = GitService(repo)
    await service.track_files(["new.txt"])
    changes = await service.status()
    assert [(c.status, c.path) for c in changes] == [("A", "new.txt")]


async def test_track_files_refuses_already_tracked_paths(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("hello\n")
    with pytest.raises(GitError, match="already-tracked"):
        await GitService(repo).track_files(["a.txt", "new.txt"])
    # nothing was staged, not even the untracked file alongside the refused one
    changes = await GitService(repo).status()
    assert [(c.status, c.path) for c in changes] == [("M", "a.txt"), ("?", "new.txt")]


async def test_untrack_files_reverts_an_add(repo):
    (repo / "new.txt").write_text("hello\n")
    service = GitService(repo)
    await service.track_files(["new.txt"])
    await service.untrack_files(["new.txt"])
    changes = await service.status()
    assert [(c.status, c.path) for c in changes] == [("?", "new.txt")]
    assert (repo / "new.txt").read_text() == "hello\n"  # file untouched on disk


async def test_untrack_files_refuses_paths_not_newly_added(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("hello\n")
    with pytest.raises(GitError, match="not newly added"):
        await GitService(repo).untrack_files(["a.txt", "new.txt"])


async def test_ignore_files_appends_to_gitignore(repo):
    (repo / "junk.txt").write_text("x\n")
    (repo / "star*.txt").write_text("x\n")
    service = GitService(repo)
    await service.ignore_files(["junk.txt", "star*.txt"])
    assert (repo / ".gitignore").read_text() == "/junk.txt\n/star\\*.txt\n"
    # the ignored files vanish from status; the .gitignore edit takes their place
    changes = await service.status()
    assert [(c.status, c.path) for c in changes] == [("?", ".gitignore")]


async def test_ignore_files_appends_after_existing_content(repo):
    (repo / ".gitignore").write_text("*.log")  # no trailing newline
    (repo / "junk.txt").write_text("x\n")
    await GitService(repo).ignore_files(["junk.txt"])
    assert (repo / ".gitignore").read_text() == "*.log\n/junk.txt\n"


async def test_ignore_files_refuses_tracked_paths(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "junk.txt").write_text("x\n")
    with pytest.raises(GitError, match="refusing to ignore"):
        await GitService(repo).ignore_files(["a.txt", "junk.txt"])
    assert not (repo / ".gitignore").exists()  # nothing written, not even the untracked one


async def test_delete_files_removes_untracked(repo):
    (repo / "junk.txt").write_text("x\n")
    service = GitService(repo)
    await service.delete_files(["junk.txt"])
    assert not (repo / "junk.txt").exists()
    assert await service.status() == []


async def test_delete_files_refuses_tracked_paths(repo):
    (repo / "a.txt").write_text("edited\n")
    with pytest.raises(GitError, match="refusing to delete"):
        await GitService(repo).delete_files(["a.txt"])
    assert (repo / "a.txt").read_text() == "edited\n"


async def test_rollback_files_restores_modified_and_deleted(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "b.txt").unlink()
    service = GitService(repo)
    await service.rollback_files(["a.txt", "b.txt"])
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "one\nmore\n"
    assert (repo / "b.txt").read_text() == "two\n"


async def test_rollback_files_reverts_a_rename(repo):
    git(repo, "mv", "b.txt", "c.txt")
    service = GitService(repo)
    changes = await service.status()
    assert [(c.status, c.path, c.old_path) for c in changes] == [("R", "c.txt", "b.txt")]
    await service.rollback_files(["c.txt"])
    assert await service.status() == []
    assert (repo / "b.txt").read_text() == "two\n"
    assert not (repo / "c.txt").exists()


async def test_rollback_files_refuses_untracked_and_added(repo):
    (repo / "new.txt").write_text("x\n")
    service = GitService(repo)
    with pytest.raises(GitError, match="refusing to roll back"):
        await service.rollback_files(["new.txt"])
    await service.track_files(["new.txt"])
    with pytest.raises(GitError, match="refusing to roll back"):
        await service.rollback_files(["new.txt"])


async def test_commit_changes_commits_only_named_paths(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "other.txt").write_text("left behind\n")
    service = GitService(repo)
    await service.commit_changes(["a.txt"], "edit a")
    assert [(c.status, c.path) for c in await service.status()] == [("?", "other.txt")]
    commits = await service.log(limit=1)
    assert commits[0].subject == "edit a"
    files = await service.commit_files(commits[0])
    assert [(f.status, f.path) for f in files] == [("M", "a.txt")]


async def test_commit_changes_handles_untracked_deleted_and_renamed(repo):
    (repo / "new.txt").write_text("brand new\n")
    (repo / "a.txt").unlink()
    git(repo, "mv", "b.txt", "c.txt")
    service = GitService(repo)
    await service.commit_changes(["new.txt", "a.txt", "c.txt"], "reshuffle")
    assert await service.status() == []
    files = await service.commit_files((await service.log(limit=1))[0])
    assert sorted((f.status, f.path) for f in files) == [
        ("A", "new.txt"),
        ("D", "a.txt"),
        ("R", "c.txt"),
    ]


async def test_commit_changes_refuses_empty_message(repo):
    (repo / "a.txt").write_text("edited\n")
    with pytest.raises(GitError, match="empty message"):
        await GitService(repo).commit_changes(["a.txt"], "   ")
    assert (repo / "a.txt").read_text() == "edited\n"


async def test_commit_changes_unstages_untracked_on_cancellation(repo):
    # the commit worker is exclusive, so a superseding action can cancel it
    # between the add of untracked paths and the commit — the files must not
    # stay staged (Grove has no staging UI that could reveal or undo that)
    service = GitService(repo)
    (repo / "new.txt").write_text("brand new\n")
    real_exec = service._exec

    async def cancel_the_commit(*args, **kwargs):
        if args[0] == "commit":
            raise asyncio.CancelledError
        return await real_exec(*args, **kwargs)

    service._exec = cancel_the_commit
    with pytest.raises(asyncio.CancelledError):
        await service.commit_changes(["new.txt"], "never lands")
    service._exec = real_exec
    assert [(c.status, c.path) for c in await service.status()] == [("?", "new.txt")]


async def test_commit_changes_refuses_paths_without_changes(repo):
    service = GitService(repo)
    with pytest.raises(GitError, match="refusing to commit"):
        await service.commit_changes(["a.txt"], "no change there")
    with pytest.raises(GitError, match="refusing to commit"):
        await service.commit_changes(["no-such.txt"], "missing")
    assert (await service.log(limit=1))[0].subject == "merge feature/x"


async def test_switch_branch_moves_head(repo):
    service = GitService(repo)
    await service.switch_branch("feature/x")
    head = (await service._run("rev-parse", "--abbrev-ref", "HEAD")).strip()
    assert head == "feature/x"


async def test_switch_branch_refuses_to_clobber_local_changes(repo):
    # a.txt differs between main and feature/x, so an uncommitted edit must block the switch
    (repo / "a.txt").write_text("uncommitted edit\n")
    with pytest.raises(GitError):
        await GitService(repo).switch_branch("feature/x")
    head = (await GitService(repo)._run("rev-parse", "--abbrev-ref", "HEAD")).strip()
    assert head == "main"
    assert (repo / "a.txt").read_text() == "uncommitted edit\n"
