"""The read-only diff helpers the AI layer feeds on."""

from grove.git.service import GitService


async def test_combined_working_diff_includes_tracked_and_untracked(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("one\nmore\nCHANGED\n")  # modify a tracked file
    (repo / "new.txt").write_text("brand new\n")  # add an untracked file
    changes = await service.status()

    diff = await service.combined_working_diff(changes)

    assert "a.txt" in diff and "CHANGED" in diff
    assert "new.txt" in diff and "brand new" in diff  # untracked via --no-index path


async def test_combined_working_diff_empty_when_clean(repo):
    service = GitService(repo)
    assert await service.combined_working_diff(await service.status()) == ""


async def test_stash_diff_includes_tracked_and_untracked(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("one\nmore\nSTASHED\n")  # modify a tracked file
    (repo / "new.txt").write_text("brand new\n")  # add an untracked file
    await service.stash_push(message="wip")
    entry = (await service.stashes())[0]

    diff = await service.stash_diff(entry)

    assert "a.txt" in diff and "STASHED" in diff
    assert "new.txt" in diff and "brand new" in diff  # untracked via the ^3 parent


async def test_stash_diff_without_untracked_files(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("one\nmore\nSTASHED\n")
    await service.stash_push(message="wip")  # no untracked files → no ^3 parent
    entry = (await service.stashes())[0]

    diff = await service.stash_diff(entry)

    assert "a.txt" in diff and "STASHED" in diff


async def test_commit_diff_shows_commit_contents(repo):
    service = GitService(repo)
    commits = await service.log(limit=10)
    add_b = next(c for c in commits if c.subject == "add b")

    diff = await service.commit_diff(add_b)

    assert "b.txt" in diff and "two" in diff


async def test_commit_diff_handles_root_commit(repo):
    service = GitService(repo)
    commits = await service.log()
    root = commits[-1]  # oldest — the initial commit has no parents
    assert not root.parents

    diff = await service.commit_diff(root)

    assert "a.txt" in diff
