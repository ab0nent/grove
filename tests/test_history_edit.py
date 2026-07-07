"""History editing: cherry-pick, revert, undo, edit message, change date, squash."""

from datetime import datetime

import pytest
from textual.widgets import TextArea

from grove.app import GroveApp
from grove.git.service import GitError, GitService, ReadOnlyViolation
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.date_modal import parse_datetime
from grove.widgets.message_modal import MessageModal
from tests.conftest import git


def commit_file(repo, name, content, message):
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "commit", "-m", message)


async def test_cherry_pick_applies_commit_from_another_branch(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    service = GitService(repo)
    picked = (await service.log("topic", limit=1))[0]
    await service.cherry_pick(picked.sha)
    head = (await service.log(limit=1))[0]
    assert head.subject == "topic work"
    assert head.sha != picked.sha  # a new commit on main, not a moved ref
    assert (repo / "t.txt").read_text() == "topic\n"
    assert await service.status() == []


async def test_cherry_pick_conflict_is_aborted(repo):
    git(repo, "checkout", "-b", "conflict")
    commit_file(repo, "a.txt", "conflicting\n", "conflict edit")
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "mainline\n", "main edit")
    service = GitService(repo)
    sha = (await service.log("conflict", limit=1))[0].sha
    with pytest.raises(GitError):
        await service.cherry_pick(sha)
    # aborted outright: no conflict markers, no sequencer state left behind
    assert await service.status() == []
    assert (await service.log(limit=1))[0].subject == "main edit"
    assert (repo / "a.txt").read_text() == "mainline\n"


async def test_revert_creates_inverse_commit(repo):
    commit_file(repo, "a.txt", "to be reverted\n", "bad change")
    service = GitService(repo)
    sha = (await service.log(limit=1))[0].sha
    await service.revert_commit(sha)
    head = (await service.log(limit=1))[0]
    assert head.subject == 'Revert "bad change"'
    assert (repo / "a.txt").read_text() == "one\nmore\n"


async def test_revert_conflict_is_aborted(repo):
    commit_file(repo, "a.txt", "v1\n", "first edit")
    commit_file(repo, "a.txt", "v2\n", "second edit")
    service = GitService(repo)
    first = (await service.log(limit=2))[1]
    with pytest.raises(GitError):
        await service.revert_commit(first.sha)
    assert await service.status() == []
    assert (await service.log(limit=1))[0].subject == "second edit"
    assert (repo / "a.txt").read_text() == "v2\n"


async def test_undo_commit_returns_changes_to_worktree(repo):
    commit_file(repo, "new.txt", "fresh\n", "add new")
    service = GitService(repo)
    head = (await service.log(limit=1))[0]
    await service.undo_commit(head.sha)
    assert (await service.log(limit=1))[0].subject == "merge feature/x"
    assert [(c.status, c.path) for c in await service.status()] == [("?", "new.txt")]
    assert (repo / "new.txt").read_text() == "fresh\n"


async def test_undo_commit_refuses_non_head_merge_and_pushed(repo):
    service = GitService(repo)
    commits = await service.log()
    with pytest.raises(GitError, match="not the current HEAD"):
        await service.undo_commit(commits[1].sha)
    with pytest.raises(GitError, match="merge"):
        await service.undo_commit(commits[0].sha)  # fixture HEAD is a merge
    commit_file(repo, "n.txt", "x\n", "pushed already")
    head = (await service.log(limit=1))[0]
    git(repo, "update-ref", "refs/remotes/origin/main", head.sha)
    with pytest.raises(GitError, match="remote"):
        await service.undo_commit(head.sha)
    assert (await service.log(limit=1))[0].sha == head.sha


async def test_undo_commit_refuses_root_commit(tmp_path_factory):
    path = tmp_path_factory.mktemp("root")
    git(path, "init", "-b", "main")
    (path / "f.txt").write_text("x\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "only")
    service = GitService(path)
    sha = (await service.log(limit=1))[0].sha
    with pytest.raises(GitError, match="root"):
        await service.undo_commit(sha)


async def test_amend_message_rewrites_message_only(repo):
    commit_file(repo, "n.txt", "x\n", "old message")
    service = GitService(repo)
    head = (await service.log(limit=1))[0]
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")  # externally staged: must NOT be swept in
    await service.amend_message(head.sha, "new message\n\nwith body")
    new_head = (await service.log(limit=1))[0]
    assert new_head.subject == "new message"
    assert await service.commit_message(new_head.sha) == "new message\n\nwith body"
    assert new_head.parents == head.parents
    files = await service.commit_files(new_head)
    assert [(f.status, f.path) for f in files] == [("A", "n.txt")]
    assert [(c.status, c.path) for c in await service.status()] == [("A", "staged.txt")]


async def test_amend_message_refusals(repo):
    service = GitService(repo)
    commits = await service.log()
    with pytest.raises(GitError, match="empty message"):
        await service.amend_message(commits[0].sha, "   ")
    with pytest.raises(GitError, match="not the current HEAD"):
        await service.amend_message(commits[1].sha, "reworded")
    git(repo, "update-ref", "refs/remotes/origin/main", commits[0].sha)
    with pytest.raises(GitError, match="remote"):
        await service.amend_message(commits[0].sha, "reworded")
    assert (await service.log(limit=1))[0].subject == "merge feature/x"


async def test_amend_date_sets_author_and_committer_date(repo):
    commit_file(repo, "n.txt", "x\n", "dated")
    service = GitService(repo)
    head = (await service.log(limit=1))[0]
    await service.amend_date(head.sha, datetime(2020, 5, 4, 13, 45))
    new_head = (await service.log(limit=1))[0]
    assert new_head.authored_at.strftime("%Y-%m-%d %H:%M") == "2020-05-04 13:45"
    committed = (await service._run("show", "-s", "--format=%cI", "HEAD")).strip()
    assert committed.startswith("2020-05-04T13:45")
    assert new_head.subject == "dated"
    assert new_head.parents == head.parents


async def test_squash_combines_trailing_run(repo):
    commit_file(repo, "s1.txt", "1\n", "step 1")
    commit_file(repo, "s2.txt", "2\n", "step 2")
    commit_file(repo, "s3.txt", "3\n", "step 3")
    (repo / "dirty.txt").write_text("uncommitted\n")  # must survive untouched
    service = GitService(repo)
    tree_before = (await service._run("rev-parse", "HEAD^{tree}")).strip()
    shas = [c.sha for c in await service.log(limit=3)]  # newest first
    await service.squash_commits(shas, "steps combined")
    log = await service.log()
    assert log[0].subject == "steps combined"
    assert log[1].subject == "merge feature/x"
    assert log[0].author_name == "Test User"
    assert (await service._run("rev-parse", "HEAD^{tree}")).strip() == tree_before
    files = await service.commit_files(log[0])
    assert sorted(f.path for f in files) == ["s1.txt", "s2.txt", "s3.txt"]
    assert [(c.status, c.path) for c in await service.status()] == [("?", "dirty.txt")]


async def test_squash_refusals(repo):
    commit_file(repo, "s1.txt", "1\n", "step 1")
    commit_file(repo, "s2.txt", "2\n", "step 2")
    service = GitService(repo)
    commits = await service.log()
    shas = [c.sha for c in commits]
    with pytest.raises(GitError, match="fewer than two"):
        await service.squash_commits(shas[:1], "m")
    with pytest.raises(GitError, match="empty message"):
        await service.squash_commits(shas[:2], "   ")
    with pytest.raises(GitError, match="trailing run"):
        await service.squash_commits(list(reversed(shas[:2])), "m")
    with pytest.raises(GitError, match="trailing run"):
        await service.squash_commits([shas[0], shas[2]], "m")  # gap in the run
    with pytest.raises(GitError, match="merge"):
        await service.squash_commits(shas[:3], "m")  # shas[2] is the merge
    git(repo, "update-ref", "refs/remotes/origin/main", shas[1])
    with pytest.raises(GitError, match="remote"):
        await service.squash_commits(shas[:2], "m")
    assert [c.sha for c in await service.log()] == shas  # nothing was rewritten


async def test_readonly_guard_blocks_history_commands_via_run(repo):
    service = GitService(repo)
    for args in (
        ("cherry-pick", "HEAD"),
        ("revert", "HEAD"),
        ("reset", "--hard"),
        ("commit-tree", "HEAD^{tree}"),
    ):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)


def test_parse_datetime_accepts_log_and_iso_formats():
    assert parse_datetime("04.05.2020 13:45") == datetime(2020, 5, 4, 13, 45)
    assert parse_datetime("04.05.2020, 13:45:30") == datetime(2020, 5, 4, 13, 45, 30)
    assert parse_datetime("2020-05-04 13:45:30") == datetime(2020, 5, 4, 13, 45, 30)
    assert parse_datetime("not a date") is None
    assert parse_datetime("") is None


async def _wait_for(pilot, predicate, tries=50):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.05)
    return predicate()


async def test_edit_message_modal_flow(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: len(graph._rows) == 4)
        await pilot.press("e")  # cursor starts on row 0 = HEAD
        assert await _wait_for(pilot, lambda: isinstance(app.screen, MessageModal))
        area = app.screen.query_one(TextArea)
        assert area.text == "merge feature/x"
        area.text = "merge feature/x (reworded)"
        await pilot.press("ctrl+s")
        subject = None
        for _ in range(50):
            subject = (await GitService(repo).log(limit=1))[0].subject
            if subject == "merge feature/x (reworded)":
                break
            await pilot.pause(0.1)
        assert subject == "merge feature/x (reworded)"


async def test_revert_confirm_flow(repo):
    commit_file(repo, "a.txt", "bad\n", "bad change")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: len(graph._rows) == 5)
        await pilot.press("r")  # cursor starts on row 0 = HEAD "bad change"
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        service = GitService(repo)
        subject = None
        for _ in range(50):
            subject = (await service.log(limit=1))[0].subject
            if subject == 'Revert "bad change"':
                break
            await pilot.pause(0.1)
        assert subject == 'Revert "bad change"'
        assert (repo / "a.txt").read_text() == "one\nmore\n"


async def test_cherry_pick_confirm_flow(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: len(graph._rows) == 4)
        graph.set_ref("topic")  # show the topic commit while main stays checked out
        assert await _wait_for(pilot, lambda: len(graph._rows) == 5)
        await pilot.press("p")  # cursor starts on row 0 = "topic work"
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        service = GitService(repo)
        subject = None
        for _ in range(50):
            subject = (await service.log(limit=1))[0].subject
            if subject == "topic work":
                break
            await pilot.pause(0.1)
        assert subject == "topic work"
        assert (repo / "t.txt").read_text() == "topic\n"


async def test_undo_commit_modal_flow(repo):
    commit_file(repo, "new.txt", "fresh\n", "add new")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: len(graph._rows) == 5)
        await pilot.press("z")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        service = GitService(repo)
        subject = None
        for _ in range(50):
            subject = (await service.log(limit=1))[0].subject
            if subject == "merge feature/x":
                break
            await pilot.pause(0.1)
        assert subject == "merge feature/x"
        assert [(c.status, c.path) for c in await service.status()] == [("?", "new.txt")]
