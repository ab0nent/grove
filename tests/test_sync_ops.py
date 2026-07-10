"""Remote sync: pull and push against a local bare origin."""

import subprocess

import pytest

from textual.widgets import DataTable

from grove.app import GroveApp
from grove.git.service import GitError, GitService, ReadOnlyViolation
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.outgoing_screen import OutgoingScreen
from tests.conftest import git
from tests.test_app import current_branch, find_node, reveal
from tests.test_branch_ops import _wait_for, commit_file, subprocess_branches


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


def publish_remote_only_branch(repo, name="topic"):
    """Push *name* to origin, then delete it locally so only the
    remote-tracking ref ``origin/<name>`` remains."""
    git(repo, "checkout", "-b", name)
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "push", "origin", name)
    git(repo, "checkout", "main")
    git(repo, "branch", "-D", name)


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


# --- outgoing preview (Step 3) ---


async def test_upstream_of_head_resolves_and_none(repo):
    service = GitService(repo)
    assert await service.upstream_of_head() is None  # no remote configured
    make_origin(repo)
    assert await service.upstream_of_head() == "origin/main"


async def test_outgoing_commits_lists_unpushed_run_newest_first(repo):
    make_origin(repo)
    commit_file(repo, "a.txt", "a\n", "first outgoing")
    commit_file(repo, "b.txt", "b\n", "second outgoing")
    commits = await GitService(repo).outgoing_commits()
    assert [c.subject for c in commits] == ["second outgoing", "first outgoing"]


async def test_outgoing_commits_empty_without_upstream(repo):
    commit_file(repo, "a.txt", "a\n", "work")  # no remote at all
    assert await GitService(repo).outgoing_commits() == []


async def test_divergence_none_without_upstream(repo):
    assert await GitService(repo).divergence() is None


async def test_readonly_guard_blocks_sync_commands(repo):
    service = GitService(repo)
    for args in (("push",), ("pull",), ("fetch",)):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)


# --- push up to here (Step 9) ---


async def test_push_up_to_pushes_only_up_to_selected_commit(repo):
    origin = make_origin(repo)
    commit_file(repo, "a.txt", "a\n", "first")
    commit_file(repo, "b.txt", "b\n", "second")
    commit_file(repo, "c.txt", "c\n", "third")
    middle = rev(repo, "HEAD~1")  # the "second" commit
    head = rev(repo)
    await GitService(repo).push_up_to(middle)
    assert rev(origin, "main") == middle  # remote advanced only to the middle commit
    assert rev(repo) == head  # local HEAD untouched
    # the newest commit is still unpushed
    outgoing = await GitService(repo).outgoing_commits()
    assert [c.subject for c in outgoing] == ["third"]


async def test_push_up_to_refuses_detached_head(repo):
    make_origin(repo)
    commit_file(repo, "a.txt", "a\n", "first")
    sha = rev(repo)
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError, match="detached"):
        await GitService(repo).push_up_to(sha)


async def test_push_up_to_refuses_without_upstream(repo):
    commit_file(repo, "a.txt", "a\n", "first")  # no remote at all
    sha = rev(repo)
    with pytest.raises(GitError, match="no upstream"):
        await GitService(repo).push_up_to(sha)


async def test_push_up_to_refuses_non_ancestor(repo):
    origin = make_origin(repo)
    remote_head = rev(origin, "main")
    git(repo, "checkout", "-b", "side")
    commit_file(repo, "s.txt", "s\n", "on side")
    side_sha = rev(repo)
    git(repo, "checkout", "main")
    with pytest.raises(GitError, match="not an ancestor"):
        await GitService(repo).push_up_to(side_sha)
    assert rev(origin, "main") == remote_head  # remote untouched


async def test_push_up_to_refuses_non_fast_forward(repo):
    origin = make_origin(repo)
    # advance origin/main from a second clone so the remote is ahead of local
    clone = repo.parent / f"{repo.name}-clone"
    git(repo, "clone", str(origin), str(clone))
    commit_file(clone, "n.txt", "remote\n", "remote work")
    git(clone, "push", "origin", "main")
    remote_head = rev(origin, "main")
    # local diverges and tries to push up to its own commit → non-fast-forward
    commit_file(repo, "l.txt", "local\n", "local work")
    sha = rev(repo)
    with pytest.raises(GitError):
        await GitService(repo).push_up_to(sha)
    assert rev(origin, "main") == remote_head  # remote history untouched


# --- force push, leased (Step 10) ---


def _diverged_from_origin(repo):
    """Push a commit to origin, then rewind and commit differently locally, so
    the local branch has diverged from ``origin/main`` (which our remote-tracking
    ref still points at). Returns the local head sha."""
    commit_file(repo, "n.txt", "remote\n", "remote work")
    git(repo, "push", "origin", "main")  # origin/main + tracking see this commit
    git(repo, "reset", "--hard", "HEAD~1")  # drop it locally
    commit_file(repo, "o.txt", "local\n", "local work")  # diverge from origin/main
    return rev(repo)


async def test_force_push_overwrites_diverged_remote(repo):
    origin = make_origin(repo)
    local_head = _diverged_from_origin(repo)
    with pytest.raises(GitError):
        await GitService(repo).push()  # plain push refused (non-fast-forward)
    await GitService(repo).force_push()
    assert rev(origin, "main") == local_head  # remote now equals local; its commit gone


async def test_force_push_lease_refuses_when_remote_moved_since_fetch(repo):
    origin = make_origin(repo)
    _diverged_from_origin(repo)
    # someone advances origin/main out of band, past what our tracking ref saw
    clone = repo.parent / f"{repo.name}-fclone"
    git(repo, "clone", str(origin), str(clone))
    commit_file(clone, "x.txt", "x\n", "sneaky remote work")
    git(clone, "push", "origin", "main")
    remote_head = rev(origin, "main")
    with pytest.raises(GitError):  # lease refusal — our tracking ref is stale
        await GitService(repo).force_push()
    assert rev(origin, "main") == remote_head  # remote untouched


async def test_force_push_refuses_detached_head(repo):
    make_origin(repo)
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError, match="detached"):
        await GitService(repo).force_push()


async def test_force_push_refuses_without_upstream(repo):
    make_origin(repo)
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    with pytest.raises(GitError, match="no upstream"):
        await GitService(repo).force_push()


async def test_push_up_to_ui_flow(repo):
    origin = make_origin(repo)
    commit_file(repo, "a.txt", "a\n", "first outgoing")
    commit_file(repo, "b.txt", "b\n", "second outgoing")
    commit_file(repo, "c.txt", "c\n", "third outgoing")
    middle = rev(repo, "HEAD~1")  # the "second" commit — row 1, newest first
    head = rev(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        assert await _wait_for(pilot, lambda: table.row_count >= 3)
        table.focus()
        table.move_cursor(row=1, animate=False)  # the middle commit
        assert await _wait_for(pilot, lambda: panel._has_upstream)
        await pilot.press("P")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: bool(app.screen._commits))
        await pilot.press("p")  # the preview is the confirmation
        assert await _wait_for(pilot, lambda: rev(origin, "main") == middle)
        assert rev(repo) == head  # local HEAD untouched
        await pilot.pause(0.3)  # let the post-push refresh_all reload settle


async def test_push_up_to_gated_off_on_pushed_commit(repo):
    make_origin(repo)  # the base commit is already on origin/main
    commit_file(repo, "a.txt", "a\n", "outgoing")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        assert await _wait_for(pilot, lambda: table.row_count >= 2)
        table.focus()
        assert await _wait_for(pilot, lambda: panel._has_upstream)
        table.move_cursor(row=0, animate=False)  # the unpushed "outgoing" commit
        await pilot.pause(0.1)
        assert panel.check_action("push_up_to", ()) is True
        table.move_cursor(row=1, animate=False)  # the base commit, already pushed
        await pilot.pause(0.1)
        assert panel.check_action("push_up_to", ()) is None


# --- checkout of a remote branch (switch --guess) ---


async def test_switch_guess_creates_local_tracking_branch(repo):
    make_origin(repo)
    publish_remote_only_branch(repo)
    service = GitService(repo)
    await service.switch_branch("topic", guess=True)
    assert await service.current_branch() == "topic"
    topic = next(r for r in await service.refs() if r.kind == "local" and r.name == "topic")
    assert topic.upstream == "origin/topic"
    assert (repo / "t.txt").read_text() == "topic\n"


async def test_switch_without_guess_refuses_remote_only_name(repo):
    make_origin(repo)
    publish_remote_only_branch(repo)
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.switch_branch("topic")  # --no-guess: never creates a branch
    assert await service.current_branch() == "main"
    assert not any(r.kind == "local" and r.name == "topic" for r in await service.refs())


async def test_switch_guess_refuses_name_matching_multiple_remotes(repo):
    make_origin(repo)
    second = repo.parent / f"{repo.name}-second.git"
    git(repo, "init", "--bare", str(second))
    git(repo, "remote", "add", "second", str(second))
    publish_remote_only_branch(repo)
    # the same branch on a second remote makes the short name ambiguous
    git(repo, "push", "second", "refs/remotes/origin/topic:refs/heads/topic")
    git(repo, "fetch", "second")
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.switch_branch("topic", guess=True)
    assert await service.current_branch() == "main"


# --- fetch --prune ---


async def test_fetch_prune_drops_deleted_remote_branch(repo):
    origin = make_origin(repo)
    # publish a branch, then let the local repo learn about it
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "push", "--set-upstream", "origin", "topic")
    git(repo, "checkout", "main")
    service = GitService(repo)
    assert any(r.name == "origin/topic" for r in await service.refs())
    # delete it on the remote out-of-band (directly in the bare repo, so the
    # local tracking ref stays stale — pushing the delete would prune it here)
    git(origin, "update-ref", "-d", "refs/heads/topic")
    assert any(r.name == "origin/topic" for r in await service.refs())
    await service.fetch_prune()
    assert not any(r.name == "origin/topic" for r in await service.refs())


async def test_fetch_prune_updates_tracking_ref(repo):
    origin = make_origin(repo)
    # advance origin/main from a second clone so the local repo is behind on refs/remotes
    clone = repo.parent / f"{repo.name}-clone"
    git(repo, "clone", str(origin), str(clone))
    commit_file(clone, "n.txt", "new\n", "remote work")
    git(clone, "push", "origin", "main")
    ahead = rev(clone)
    service = GitService(repo)
    assert rev(repo, "origin/main") != ahead  # tracking ref still stale
    await service.fetch_prune()
    assert rev(repo, "origin/main") == ahead


async def test_fetch_prune_works_on_detached_head(repo):
    make_origin(repo)
    git(repo, "checkout", "--detach")
    await GitService(repo).fetch_prune()  # fetch needs no branch; must not raise


# --- UI flows ---


async def _focused_tree(app, pilot):
    from textual.widgets import Tree

    await pilot.press("2")
    panel = app.query_one(BranchTreePanel)
    # under full-suite load the panel's children may not be composed yet
    assert await _wait_for(pilot, lambda: bool(panel.query(Tree)))
    tree = panel.query_one(Tree)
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
        # a branch with an upstream shows the Outgoing preview, not a plain modal
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: bool(app.screen._commits))
        assert app.screen._commits[0].subject == "new work"
        await pilot.press("p")  # the screen itself is the confirmation
        assert await _wait_for(pilot, lambda: rev(origin, "main") == rev(repo))


async def test_push_outgoing_cancel_does_not_push(repo):
    origin = make_origin(repo)
    remote_head = rev(origin, "main")
    commit_file(repo, "n.txt", "new\n", "new work")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert rev(origin, "main") == remote_head  # nothing pushed


async def test_push_publish_flow_needs_second_confirmation(repo):
    # fallback path: make_origin never sets origin/HEAD (a bare init + push
    # doesn't), so the publish preview can't resolve a base and the plain
    # ConfirmModal → publish flow is used instead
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


async def test_default_remote_branch(repo):
    make_origin(repo)
    assert await GitService(repo).default_remote_branch() is None  # unset by default
    git(repo, "remote", "set-head", "origin", "main")
    assert await GitService(repo).default_remote_branch() == "origin/main"


async def test_outgoing_commits_over_base(repo):
    make_origin(repo)
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t1.txt", "1\n", "topic one")
    commit_file(repo, "t2.txt", "2\n", "topic two")
    # the commits this branch introduces over origin/main, newest first
    commits = await GitService(repo).outgoing_commits(base="origin/main")
    assert [c.subject for c in commits] == ["topic two", "topic one"]


async def test_publish_preview_shown_and_publishes(repo):
    origin = make_origin(repo)
    git(repo, "remote", "set-head", "origin", "main")  # origin/HEAD → origin/main
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    head = rev(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        # no upstream + origin/HEAD resolvable → the publish preview, not a modal
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: app.screen._loaded)
        assert app.screen._publish is True
        # it previews the commits over origin/main
        assert app.screen._commits and app.screen._commits[0].subject == "topic work"
        # force push is never offered while publishing
        assert app.screen.check_action("force_push", ()) is None
        await pilot.press("p")  # the preview is the publish confirmation
        assert await _wait_for(pilot, lambda: rev(origin, "topic") == head)
        # the branch now tracks origin/topic (published with --set-upstream)
        upstream = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "topic@{u}"],
            capture_output=True, text=True,
        ).stdout.strip()
        assert upstream == "origin/topic"
        await pilot.pause(0.3)  # let the post-push refresh_all settle


async def test_force_push_ui_double_confirm_flow(repo):
    origin = make_origin(repo)
    local_head = _diverged_from_origin(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        # upstream exists → the outgoing preview is shown first
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        await pilot.press("p")  # confirm the preview → the plain push is rejected
        # first force-push confirmation
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "OVERWRITES" in app.screen.summary,
        )
        await pilot.press("enter")
        # second, stronger confirmation
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "discarded for everyone" in app.screen.summary,
        )
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: rev(origin, "main") == local_head)
        await pilot.pause(0.3)  # let the post-push refresh_all settle


async def test_force_push_ui_cancel_at_first_modal(repo):
    origin = make_origin(repo)
    _diverged_from_origin(repo)
    remote_head = rev(origin, "main")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        await pilot.press("p")
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "OVERWRITES" in app.screen.summary,
        )
        await pilot.press("escape")  # cancel before any force-push
        await pilot.pause(0.3)
        assert rev(origin, "main") == remote_head  # remote untouched


async def test_force_push_from_outgoing_preview(repo):
    origin = make_origin(repo)
    local_head = _diverged_from_origin(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: app.screen._loaded)
        # behind the upstream → the preview offers the force-push key
        assert app.screen.check_action("force_push", ()) is True
        await pilot.press("F")
        # the same double confirmation as the rejected-push path, with the
        # first modal explaining the behind state instead of a rejection
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "OVERWRITES" in app.screen.summary,
        )
        assert "behind" in app.screen.summary
        await pilot.press("enter")
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "discarded for everyone" in app.screen.summary,
        )
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: rev(origin, "main") == local_head)
        await pilot.pause(0.3)  # let the post-push refresh_all settle


async def test_force_push_from_outgoing_preview_when_ahead_only(repo):
    # force push is always offered in the preview (not just when behind); for
    # an ahead-only branch it is a plain fast-forward, so the confirmations say
    # so instead of warning about discarded commits
    origin = make_origin(repo)
    commit_file(repo, "n.txt", "new\n", "new work")  # ahead only, not behind
    local_head = rev(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: app.screen._loaded)
        assert app.screen.check_action("force_push", ()) is True  # offered even ahead-only
        await pilot.press("F")
        # first confirmation: honest ahead-only wording, no "OVERWRITES"/"discarded"
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal) and "ahead of" in app.screen.summary,
        )
        assert "OVERWRITES" not in app.screen.summary
        await pilot.press("enter")
        assert await _wait_for(
            pilot,
            lambda: isinstance(app.screen, ConfirmModal)
            and "nothing is discarded" in app.screen.summary,
        )
        await pilot.press("enter")
        # the leased force-push fast-forwards origin exactly like a plain push
        assert await _wait_for(pilot, lambda: rev(origin, "main") == local_head)
        await pilot.pause(0.3)  # let the post-push refresh_all settle


async def test_outgoing_force_key_gated_off_when_up_to_date(repo):
    make_origin(repo)  # main already on origin, nothing outgoing
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await _focused_tree(app, pilot)
        await pilot.press("p")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: app.screen._loaded)
        # nothing to push and not behind → both push and force are inert
        assert app.screen.check_action("push", ()) is None
        assert app.screen.check_action("force_push", ()) is None
        await pilot.press("F")
        await pilot.pause(0.2)
        assert isinstance(app.screen, OutgoingScreen)  # no confirmation appeared


async def test_push_up_to_preview_never_offers_force(repo):
    make_origin(repo)
    _diverged_from_origin(repo)
    commit_file(repo, "p.txt", "p\n", "second local")  # two unpushed commits
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        assert await _wait_for(pilot, lambda: table.row_count >= 2)
        table.focus()
        assert await _wait_for(pilot, lambda: panel._has_upstream)
        table.move_cursor(row=0, animate=False)  # an unpushed commit
        await pilot.press("P")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, OutgoingScreen))
        assert await _wait_for(pilot, lambda: app.screen._loaded)
        # the branch is behind, but push-up-to is fast-forward only — no force
        assert app.screen._behind > 0
        assert app.screen.check_action("force_push", ()) is None
        await pilot.press("escape")
        await pilot.pause(0.2)


async def test_checkout_remote_branch_creates_local_tracking(repo):
    make_origin(repo)
    publish_remote_only_branch(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tree = await _focused_tree(app, pilot)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "origin/topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "origin/topic"))
        panel = app.query_one(BranchTreePanel)
        assert panel.check_action("checkout", ()) is True  # enter offers itself
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: current_branch(repo) == "topic")
        upstream = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "@{upstream}"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        assert upstream == "origin/topic"


async def test_checkout_remote_branch_with_existing_local_checks_it_out(repo):
    make_origin(repo)
    git(repo, "push", "origin", "feature/x")  # local feature/x already exists
    local_sha = rev(repo, "feature/x")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tree = await _focused_tree(app, pilot)
        assert await _wait_for(
            pilot, lambda: find_node(tree.root, "origin/feature/x") is not None
        )
        await reveal(pilot, tree, find_node(tree.root, "origin/feature/x"))
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: current_branch(repo) == "feature/x")
        assert rev(repo) == local_sha  # the existing local branch, not a new one


async def test_fetch_confirm_flow_invokes_prune(repo):
    """The tree's `f` key confirms, then calls the sanctioned ``fetch_prune``.

    We assert the wiring (confirm → invoke) rather than the on-disk prune
    outcome: whether ``git fetch --prune`` actually drops a stale ref races
    against git's own ref packing when other git reads run concurrently (as
    they do while the Log screen redraws under the test pilot), so the prune
    result is git's behavior, covered deterministically by
    ``test_fetch_prune_drops_deleted_remote_branch`` at the service layer.
    """
    make_origin(repo)
    calls: list[bool] = []
    app = GroveApp(repo)
    original = GitService.fetch_prune

    async def spy(self):
        calls.append(True)
        return await original(self)

    GitService.fetch_prune = spy
    try:
        async with app.run_test(size=(160, 48)) as pilot:
            await pilot.pause(0.3)
            await _focused_tree(app, pilot)
            await pilot.press("f")
            assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
            await pilot.press("enter")
            assert await _wait_for(pilot, lambda: bool(calls))
    finally:
        GitService.fetch_prune = original


# --- delete remote branch ---


def remote_branch_exists(origin, name):
    result = subprocess.run(
        ["git", "-C", str(origin), "show-ref", "--verify", "--quiet", f"refs/heads/{name}"],
        capture_output=True,
    )
    return result.returncode == 0


async def test_delete_remote_branch_removes_branch_on_origin(repo):
    origin = make_origin(repo)
    publish_remote_only_branch(repo)
    service = GitService(repo)
    assert remote_branch_exists(origin, "topic")
    await service.delete_remote_branch("origin", "topic")
    assert not remote_branch_exists(origin, "topic")
    # the local remote-tracking ref is dropped by the push too
    assert not any(r.name == "origin/topic" for r in await service.refs())


async def test_delete_remote_branch_refuses_unknown_tracking_ref(repo):
    make_origin(repo)
    with pytest.raises(GitError, match="no remote-tracking ref"):
        await GitService(repo).delete_remote_branch("origin", "nope")


async def test_delete_remote_branch_refuses_head_and_empty_names(repo):
    make_origin(repo)
    service = GitService(repo)
    with pytest.raises(GitError, match="refusing to delete"):
        await service.delete_remote_branch("origin", "HEAD")
    with pytest.raises(GitError, match="refusing to delete"):
        await service.delete_remote_branch("origin", "  ")
    with pytest.raises(GitError, match="refusing to delete"):
        await service.delete_remote_branch("", "main")


async def test_delete_remote_branch_confirm_flow(repo):
    origin = make_origin(repo)
    publish_remote_only_branch(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tree = await _focused_tree(app, pilot)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "origin/topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "origin/topic"))
        panel = app.query_one(BranchTreePanel)
        assert panel.check_action("delete_branch", ()) is True  # x offers itself
        assert panel.check_action("rename_branch", ()) is None  # but rename stays local-only
        await pilot.press("x")
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Delete remote branch"
        )
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: not remote_branch_exists(origin, "topic"))


async def test_delete_local_branch_offers_tracked_remote_deletion(repo):
    origin = make_origin(repo)
    # a local branch with an upstream, merged into main so plain -d succeeds
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "push", "--set-upstream", "origin", "topic")
    git(repo, "checkout", "main")
    git(repo, "merge", "--no-ff", "topic", "-m", "merge topic")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tree = await _focused_tree(app, pilot)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "topic"))
        await pilot.press("x")
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Delete branch"
        )
        await pilot.press("enter")
        # the local delete lands, then the JetBrains-style follow-up appears
        assert await _wait_for(pilot, lambda: "topic" not in subprocess_branches(repo))
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Delete remote branch"
        )
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: not remote_branch_exists(origin, "topic"))


async def test_declining_tracked_remote_deletion_keeps_remote_branch(repo):
    origin = make_origin(repo)
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "push", "--set-upstream", "origin", "topic")
    git(repo, "checkout", "main")
    git(repo, "merge", "--no-ff", "topic", "-m", "merge topic")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tree = await _focused_tree(app, pilot)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "topic"))
        await pilot.press("x")
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Delete branch"
        )
        await pilot.press("enter")
        assert await _wait_for(
            pilot, lambda: getattr(app.screen, "title_text", "") == "Delete remote branch"
        )
        await pilot.press("escape")  # decline: the remote branch must survive
        await pilot.pause(0.3)
        assert remote_branch_exists(origin, "topic")
