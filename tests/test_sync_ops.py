"""Remote sync: pull and push against a local bare origin."""

import subprocess

import pytest

from grove.app import GroveApp
from grove.git.service import GitError, GitService, ReadOnlyViolation
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.confirm_modal import ConfirmModal
from tests.conftest import git
from tests.test_app import find_node
from tests.test_branch_ops import _wait_for, commit_file


def make_origin(repo):
    """Bare sibling repo wired up as origin, with main pushed and tracking."""
    origin = repo.parent / f"{repo.name}-origin.git"
    git(repo, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    # pin the behavior GitService documents, whatever the user's global config says
    git(repo, "config", "push.default", "simple")
    git(repo, "config", "push.autoSetupRemote", "false")
    git(repo, "push", "--set-upstream", "origin", "main")
    return origin


def rev(path, ref="HEAD"):
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", ref], capture_output=True, text=True
    )
    return result.stdout.strip()


# --- pull ---


async def test_pull_fast_forwards_to_upstream(repo):
    make_origin(repo)
    commit_file(repo, "n.txt", "new\n", "new work")
    git(repo, "push", "origin", "main")
    pushed = rev(repo)
    git(repo, "reset", "--hard", "HEAD~1")  # fall behind the remote
    service = GitService(repo)
    await service.pull()
    assert rev(repo) == pushed
    assert (repo / "n.txt").read_text() == "new\n"
    assert await service.status() == []


async def test_pull_reports_already_up_to_date(repo):
    make_origin(repo)
    output = await GitService(repo).pull()
    assert "Already up to date" in output


async def test_pull_merges_diverged_upstream(repo):
    make_origin(repo)
    commit_file(repo, "n.txt", "remote\n", "remote work")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    commit_file(repo, "o.txt", "local\n", "local work")
    service = GitService(repo)
    await service.pull()
    head = (await service.log(limit=1))[0]
    assert head.is_merge
    assert (repo / "n.txt").read_text() == "remote\n"
    assert (repo / "o.txt").read_text() == "local\n"
    assert await service.status() == []


async def test_pull_conflict_is_aborted(repo):
    make_origin(repo)
    commit_file(repo, "a.txt", "remote version\n", "remote edit")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    commit_file(repo, "a.txt", "local version\n", "local edit")
    before = rev(repo)
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.pull()
    # aborted outright: no conflict markers, no MERGE_HEAD left behind
    assert rev(repo) == before
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "local version\n"


async def test_pull_refuses_to_clobber_local_changes(repo):
    make_origin(repo)
    commit_file(repo, "n.txt", "remote\n", "remote work")
    git(repo, "push", "origin", "main")
    git(repo, "reset", "--hard", "HEAD~1")
    (repo / "n.txt").write_text("local\n")  # untracked file the merge would overwrite
    with pytest.raises(GitError):
        await GitService(repo).pull()
    assert (repo / "n.txt").read_text() == "local\n"


async def test_pull_refuses_without_upstream(repo):
    with pytest.raises(GitError):  # no remote configured at all
        await GitService(repo).pull()


async def test_pull_refuses_detached_head(repo):
    make_origin(repo)
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError):  # git itself: not currently on a branch
        await GitService(repo).pull()


# --- push ---


async def test_push_updates_origin(repo):
    origin = make_origin(repo)
    commit_file(repo, "n.txt", "new\n", "new work")
    await GitService(repo).push()
    assert rev(origin, "main") == rev(repo)


async def test_push_refuses_non_fast_forward(repo):
    origin = make_origin(repo)
    commit_file(repo, "n.txt", "remote\n", "remote work")
    git(repo, "push", "origin", "main")
    remote_head = rev(origin, "main")
    git(repo, "reset", "--hard", "HEAD~1")
    commit_file(repo, "o.txt", "local\n", "local work")  # diverged from origin/main
    with pytest.raises(GitError):
        await GitService(repo).push()
    assert rev(origin, "main") == remote_head  # remote history untouched


async def test_push_without_upstream_refused_then_publishes(repo):
    origin = make_origin(repo)
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    service = GitService(repo)
    with pytest.raises(GitError, match="no upstream"):
        await service.push()
    await service.push(set_upstream=True)
    assert rev(origin, "topic") == rev(repo)
    upstream = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "@{upstream}"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert upstream == "origin/topic"


async def test_push_refuses_detached_head(repo):
    make_origin(repo)
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError, match="detached"):
        await GitService(repo).push()


async def test_readonly_guard_blocks_sync_commands(repo):
    service = GitService(repo)
    for args in (("push",), ("pull",), ("fetch",)):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)


# --- UI flows ---


async def _focused_tree(app, pilot):
    from textual.widgets import Tree

    await pilot.press("2")
    tree = app.query_one(BranchTreePanel).query_one(Tree)
    assert await _wait_for(pilot, lambda: find_node(tree.root, "main") is not None)
    tree.focus()
    return tree


async def test_pull_confirm_flow(repo):
    make_origin(repo)
    commit_file(repo, "n.txt", "new\n", "new work")
    git(repo, "push", "origin", "main")
    pushed = rev(repo)
    git(repo, "reset", "--hard", "HEAD~1")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("u")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: rev(repo) == pushed)


async def test_push_confirm_flow(repo):
    origin = make_origin(repo)
    commit_file(repo, "n.txt", "new\n", "new work")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: rev(origin, "main") == rev(repo))


async def test_push_publish_flow_needs_second_confirmation(repo):
    origin = make_origin(repo)
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Push"
        )
        await pilot.press("enter")
        # plain push fails (no upstream) and the publish confirmation appears
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Publish branch"
        )
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: rev(origin, "topic") == rev(repo))
