"""Branch management: create, delete, rename, rebase-onto, and merge."""

import pytest
from textual.widgets import Input, Tree

from grove.app import GroveApp
from grove.git.service import GitError, GitService, ReadOnlyViolation
from grove.widgets.branch_modal import BranchNameModal
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.confirm_modal import ConfirmModal
from tests.conftest import git
from tests.test_app import current_branch, find_node, reveal


def commit_file(repo, name, content, message):
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "commit", "-m", message)


# --- create ---


async def test_create_branch_at_head(repo):
    service = GitService(repo)
    head = (await service.log(limit=1))[0].sha
    await service.create_branch("topic")
    assert await service.current_branch() == "topic"
    assert (await service.log(limit=1))[0].sha == head


async def test_create_branch_at_start_point(repo):
    service = GitService(repo)
    feature_head = (await service.log("feature/x", limit=1))[0].sha
    await service.create_branch("topic", "feature/x")
    assert await service.current_branch() == "topic"
    assert (await service.log(limit=1))[0].sha == feature_head


async def test_create_branch_refuses_existing_name_and_empty_name(repo):
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.create_branch("feature/x")
    with pytest.raises(GitError, match="empty name"):
        await service.create_branch("   ")
    assert await service.current_branch() == "main"


async def test_create_branch_refuses_to_clobber_local_changes(repo):
    (repo / "a.txt").write_text("local edit\n")
    service = GitService(repo)
    # a.txt differs between main and feature/x, so the checkout would clobber the edit
    with pytest.raises(GitError):
        await service.create_branch("topic", "feature/x")
    assert await service.current_branch() == "main"
    assert (repo / "a.txt").read_text() == "local edit\n"


# --- delete ---


async def test_delete_branch_removes_merged_branch(repo):
    service = GitService(repo)
    await service.delete_branch("feature/x")  # merged into main by the fixture
    assert "feature/x" not in {r.name for r in await service.refs()}


async def test_delete_branch_refuses_unmerged_without_force(repo):
    git(repo, "checkout", "-b", "wip")
    commit_file(repo, "w.txt", "wip\n", "wip work")
    git(repo, "checkout", "main")
    service = GitService(repo)
    with pytest.raises(GitError, match="not fully merged"):
        await service.delete_branch("wip")
    await service.delete_branch("wip", force=True)
    assert "wip" not in {r.name for r in await service.refs()}


async def test_delete_branch_refuses_checked_out_branch(repo):
    with pytest.raises(GitError):
        await GitService(repo).delete_branch("main")


# --- rename ---


async def test_rename_branch_keeps_commit(repo):
    service = GitService(repo)
    sha = (await service.log("feature/x", limit=1))[0].sha
    await service.rename_branch("feature/x", "feature/y")
    names = {r.name for r in await service.refs()}
    assert "feature/y" in names and "feature/x" not in names
    assert (await service.log("feature/y", limit=1))[0].sha == sha


async def test_rename_current_branch_stays_checked_out(repo):
    service = GitService(repo)
    await service.rename_branch("main", "trunk")
    assert await service.current_branch() == "trunk"


async def test_rename_branch_refuses_existing_target_and_empty_name(repo):
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.rename_branch("feature/x", "main")
    with pytest.raises(GitError, match="empty branch name"):
        await service.rename_branch("feature/x", " ")


# --- rebase ---


async def test_rebase_replays_commits_onto_target(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    git(repo, "checkout", "topic")
    service = GitService(repo)
    await service.rebase_branch("main")
    subjects = [c.subject for c in await service.log(limit=2)]
    assert subjects == ["topic work", "main work"]  # linear history, topic on top
    assert await service.current_branch() == "topic"
    assert await service.status() == []


async def test_rebase_conflict_is_aborted(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "a.txt", "topic version\n", "topic edit")
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")
    git(repo, "checkout", "topic")
    service = GitService(repo)
    before = (await service.log(limit=1))[0].sha
    with pytest.raises(GitError):
        await service.rebase_branch("main")
    # aborted outright: branch, working tree, and status as they were
    assert await service.current_branch() == "topic"
    assert (await service.log(limit=1))[0].sha == before
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "topic version\n"


async def test_rebase_refuses_commits_already_on_a_remote(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    head = (await GitService(repo).log(limit=1))[0].sha
    git(repo, "update-ref", "refs/remotes/origin/topic", head)
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    git(repo, "checkout", "topic")
    with pytest.raises(GitError, match="remote"):
        await GitService(repo).rebase_branch("main")
    assert (await GitService(repo).log(limit=1))[0].sha == head


async def test_rebase_refuses_detached_head(repo):
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError, match="detached"):
        await GitService(repo).rebase_branch("feature/x")


async def test_rebase_refuses_dirty_worktree(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    git(repo, "checkout", "topic")
    (repo / "t.txt").write_text("uncommitted\n")
    service = GitService(repo)
    with pytest.raises(GitError):  # git itself refuses: unstaged changes
        await service.rebase_branch("main")
    assert (repo / "t.txt").read_text() == "uncommitted\n"


# --- merge ---


async def test_merge_creates_merge_commit(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    service = GitService(repo)
    await service.merge_branch("topic")
    head = (await service.log(limit=1))[0]
    assert head.is_merge
    assert (repo / "t.txt").read_text() == "topic\n"
    assert await service.current_branch() == "main"
    assert await service.status() == []


async def test_merge_fast_forwards_when_possible(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    service = GitService(repo)
    topic_head = (await service.log("topic", limit=1))[0].sha
    await service.merge_branch("topic")
    assert (await service.log(limit=1))[0].sha == topic_head
    assert await service.current_branch() == "main"


async def test_merge_conflict_is_aborted(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "a.txt", "topic version\n", "topic edit")
    git(repo, "checkout", "main")
    commit_file(repo, "a.txt", "main version\n", "main edit")
    service = GitService(repo)
    before = (await service.log(limit=1))[0].sha
    with pytest.raises(GitError):
        await service.merge_branch("topic")
    # aborted outright: no conflict markers, no MERGE_HEAD left behind
    assert (await service.log(limit=1))[0].sha == before
    assert await service.status() == []
    assert (repo / "a.txt").read_text() == "main version\n"


async def test_merge_refuses_to_clobber_local_changes(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    (repo / "t.txt").write_text("local\n")  # untracked file the merge would overwrite
    service = GitService(repo)
    with pytest.raises(GitError):
        await service.merge_branch("topic")
    assert (repo / "t.txt").read_text() == "local\n"


async def test_merge_refuses_detached_head(repo):
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError, match="detached"):
        await GitService(repo).merge_branch("feature/x")


async def test_ref_exists(repo):
    service = GitService(repo)
    assert await service.ref_exists("feature/x")
    assert await service.ref_exists("v0.1")
    assert not await service.ref_exists("no-such-branch")


async def test_readonly_guard_blocks_branch_mutations(repo):
    service = GitService(repo)
    for args in (
        ("rebase", "main"),
        ("merge", "feature/x"),
        ("switch", "--create", "x"),
        ("branch", "--move", "feature/x", "y"),
        ("branch", "--delete", "feature/x"),
    ):
        with pytest.raises(ReadOnlyViolation):
            await service._run(*args)


# --- UI flows ---


async def _wait_for(pilot, predicate, tries=50):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.1)
    return predicate()


def _modal_input(app, modal_type):
    """The modal's Input once the modal AND its children are mounted, else None
    (the screen lands on the stack before its compose children exist)."""
    if not isinstance(app.screen, modal_type):
        return None
    inputs = app.screen.query(Input)
    return inputs.first() if inputs else None


async def test_new_branch_modal_flow(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "main") is not None)
        tree.focus()
        await pilot.press("n")
        assert await _wait_for(pilot, lambda: _modal_input(app, BranchNameModal) is not None)
        # the modal's enter binding must win over the Input's hidden one, so
        # the footer advertises it
        enter = app.screen.active_bindings["enter"].binding
        assert enter.show and enter.description == "OK"
        _modal_input(app, BranchNameModal).value = "fresh-branch"
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: current_branch(repo) == "fresh-branch")


async def test_new_branch_from_commit_in_graph_flow(repo):
    from textual.widgets import DataTable

    from grove.widgets.commit_graph import CommitGraphPanel

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: len(graph._rows) == 4)
        table = graph.query_one(DataTable)
        table.focus()
        table.move_cursor(row=3)  # the root commit "initial"
        await pilot.pause(0.1)
        start_sha = graph._rows[3].commit.sha
        await pilot.press("n")
        assert await _wait_for(pilot, lambda: _modal_input(app, BranchNameModal) is not None)
        _modal_input(app, BranchNameModal).value = "from-initial"
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: current_branch(repo) == "from-initial")
        service = GitService(repo)
        assert (await service.log(limit=1))[0].sha == start_sha


async def test_delete_branch_confirm_flow(repo):
    git(repo, "branch", "throwaway")  # merged: plain -d succeeds after one confirm
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "throwaway") is not None)
        await reveal(pilot, tree, find_node(tree.root, "throwaway"))
        tree.focus()
        await pilot.press("x")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")

        def gone():
            branches = subprocess_branches(repo)
            return "throwaway" not in branches

        assert await _wait_for(pilot, gone)


async def test_rename_branch_modal_flow(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "feature/x") is not None)
        await reveal(pilot, tree, find_node(tree.root, "feature/x"))
        tree.focus()
        await pilot.press("m")
        assert await _wait_for(pilot, lambda: _modal_input(app, BranchNameModal) is not None)
        modal_input = _modal_input(app, BranchNameModal)
        assert modal_input.value == "feature/x"  # prefilled with the old name
        modal_input.value = "feature/renamed"
        await pilot.press("enter")
        assert await _wait_for(pilot, lambda: "feature/renamed" in subprocess_branches(repo))


async def test_rebase_confirm_flow(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    git(repo, "checkout", "topic")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "main") is not None)
        await reveal(pilot, tree, find_node(tree.root, "main"))
        tree.focus()
        await pilot.press("r")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")

        service = GitService(repo)

        async def rebased():
            return [c.subject for c in await service.log(limit=2)] == [
                "topic work",
                "main work",
            ]

        done = False
        for _ in range(50):
            if await rebased():
                done = True
                break
            await pilot.pause(0.1)
        assert done


async def test_merge_confirm_flow(repo):
    git(repo, "checkout", "-b", "topic")
    commit_file(repo, "t.txt", "topic\n", "topic work")
    git(repo, "checkout", "main")
    commit_file(repo, "m.txt", "main\n", "main work")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "topic") is not None)
        await reveal(pilot, tree, find_node(tree.root, "topic"))
        tree.focus()
        await pilot.press("M")  # shift+m
        assert await _wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("enter")

        service = GitService(repo)

        async def merged():
            head = (await service.log(limit=1))[0]
            return head.is_merge and (repo / "t.txt").exists()

        done = False
        for _ in range(50):
            if await merged():
                done = True
                break
            await pilot.pause(0.1)
        assert done
        assert await service.current_branch() == "main"


async def test_rename_retargets_log_filtered_on_old_name(repo):
    from grove.widgets.commit_graph import CommitGraphPanel

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        graph = app.query_one(CommitGraphPanel)
        assert await _wait_for(pilot, lambda: find_node(tree.root, "feature/x") is not None)
        graph.set_ref("feature/x")  # log filtered on the branch about to be renamed
        assert await _wait_for(pilot, lambda: graph.border_title == "Log: feature/x")
        await reveal(pilot, tree, find_node(tree.root, "feature/x"))
        tree.focus()
        await pilot.press("m")
        assert await _wait_for(pilot, lambda: _modal_input(app, BranchNameModal) is not None)
        _modal_input(app, BranchNameModal).value = "feature/renamed"
        await pilot.press("enter")
        # the log follows the rename instead of erroring on the vanished name
        assert await _wait_for(pilot, lambda: graph._ref == "feature/renamed")


async def test_log_filter_falls_back_to_head_when_branch_vanishes(repo):
    from grove.widgets.commit_graph import CommitGraphPanel

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")
        graph = app.query_one(CommitGraphPanel)
        graph.set_ref("feature/x")
        assert await _wait_for(pilot, lambda: graph.border_title == "Log: feature/x")
        git(repo, "branch", "-d", "feature/x")  # deleted outside Grove
        graph.reload()
        assert await _wait_for(pilot, lambda: graph._ref == "HEAD")


def subprocess_branches(repo):
    import subprocess

    result = subprocess.run(
        ["git", "-C", str(repo), "branch", "--format=%(refname:short)"],
        capture_output=True,
        text=True,
    )
    return set(result.stdout.split())
