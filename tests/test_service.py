"""Integration tests against a real temporary git repository (fixture in conftest.py)."""

import pytest

from grove.git.service import GitError, GitService, ReadOnlyViolation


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


async def test_git_error_on_bad_ref(repo):
    with pytest.raises(GitError):
        await GitService(repo).log("no-such-ref")


async def test_readonly_guard_blocks_mutating_commands(repo):
    service = GitService(repo)
    for args in (
        ("commit", "-m", "x"),
        ("checkout", "main"),
        ("add", "."),
        ("stash",),
        ("branch", "-d", "feature/x"),  # branch allowed only in --contains form
    ):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)
    assert await service.branches_containing("HEAD")  # --contains form still works
