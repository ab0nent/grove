"""Footer keys follow the selection: check_action gates across the tabs.

Every key the footer shows must currently act — a key that would only
notify ("select a local branch…") or do nothing hides instead. These tests
pin the gates added per panel: Local Changes (diff/annotate/summarize need
changes; list keys hide while typing a commit message), Stash (everything
needs a selected stash), the commit graph (history keys follow the selected
commit), the commit details file tree, and the branch tree (keys follow the
selected ref's kind).
"""

from textual.widgets import DataTable, Input, Tree

from grove.app import GroveApp
from grove.git.models import FileChange
from grove.views.changes_view import ChangesView
from grove.views.stash_view import StashView
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.changes_list import ChangesListPanel
from grove.widgets.commit_details import CommitDetailsPanel
from grove.widgets.commit_graph import CommitGraphPanel
from tests.conftest import git
from tests.test_app import find_node, reveal, wait_for_rows


async def wait_for(pilot, predicate, tries=50):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.05)
    return predicate()


# --- Local Changes ---------------------------------------------------------


async def test_changes_keys_hidden_with_no_changes(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        view = app.query_one(ChangesView)
        panel = app.query_one(ChangesListPanel)
        assert await wait_for(pilot, lambda: panel._loaded)
        assert view.check_action("toggle_layout", ()) is None
        assert view.check_action("toggle_annotations", ()) is None
        assert view.check_action("summarize", ()) is None


async def test_annotate_follows_the_cursor_file(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("untracked\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        view = app.query_one(ChangesView)
        panel = app.query_one(ChangesListPanel)
        assert await wait_for(pilot, lambda: len(panel._changes) == 2)
        table = panel.query_one(DataTable)
        # cursor on the tracked modification: everything applies
        assert panel._changes[0].status == "M"
        assert view.check_action("toggle_layout", ()) is True
        assert view.check_action("toggle_annotations", ()) is True
        # cursor on the untracked file: nothing for git blame to read
        table.move_cursor(row=1, animate=False)
        await pilot.pause()
        assert panel._changes[1].status == "?"
        assert view.check_action("toggle_layout", ()) is True
        assert view.check_action("toggle_annotations", ()) is None


async def test_list_keys_hidden_while_typing_commit_message(repo):
    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        view = app.query_one(ChangesView)
        panel = app.query_one(ChangesListPanel)
        assert await wait_for(pilot, lambda: len(panel._changes) == 1)
        assert panel.check_action("stash", ()) is True
        await pilot.press("c")  # focus the commit message editor
        await pilot.pause()
        # s/z/space… would be text in the editor — the footer must not offer them
        assert panel.check_action("stash", ()) is None
        assert panel.check_action("rollback", ()) is None
        assert view.check_action("toggle_layout", ()) is None


# --- Stash -----------------------------------------------------------------


async def test_stash_keys_hidden_with_no_stashes(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("5")
        view = app.query_one(StashView)
        for action in ("unstash", "pop", "drop", "toggle_select", "open_diff"):
            assert view.check_action(action, ()) is None


async def test_stash_keys_follow_the_selected_stash(repo):
    (repo / "a.txt").write_text("stash me\n")
    git(repo, "stash")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("5")
        view = app.query_one(StashView)
        assert await wait_for(pilot, lambda: view._current is not None and view._files)
        for action in ("unstash", "pop", "drop", "toggle_select", "open_diff"):
            assert view.check_action(action, ()) is True


# --- Log: commit graph -----------------------------------------------------


async def test_history_keys_follow_the_selected_commit(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        await wait_for_rows(pilot, table)
        # row 0 is the HEAD merge commit: reword/redate apply, but
        # cherry-pick/revert/undo refuse merges and squash needs a run
        head = panel._rows[0].commit
        assert head.is_merge and "HEAD" in head.refs
        assert panel.check_action("edit_message", ()) is True
        assert panel.check_action("edit_date", ()) is True
        assert panel.check_action("cherry_pick", ()) is None
        assert panel.check_action("revert_commit", ()) is None
        assert panel.check_action("undo_commit", ()) is None
        assert panel.check_action("squash", ()) is None
        # a non-HEAD, non-merge commit: pick/revert apply, the HEAD-only
        # rewrites hide, and the squash run would cross the merge above
        table.move_cursor(row=1, animate=False)
        await pilot.pause()
        assert not panel._rows[1].commit.is_merge
        assert panel.check_action("cherry_pick", ()) is True
        assert panel.check_action("revert_commit", ()) is True
        assert panel.check_action("edit_message", ()) is None
        assert panel.check_action("undo_commit", ()) is None
        assert panel.check_action("squash", ()) is None
        # with the search input focused, every letter is search text
        panel.query_one("#log-search", Input).focus()
        await pilot.pause()
        assert panel.check_action("cherry_pick", ()) is None
        assert panel.check_action("focus_search", ()) is None


async def test_squash_offered_for_an_unpushed_linear_run(repo):
    # two non-merge commits above the fixture's merge end at HEAD now
    (repo / "a.txt").write_text("more\n")
    git(repo, "commit", "-am", "one more")
    (repo / "a.txt").write_text("even more\n")
    git(repo, "commit", "-am", "and another")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        await wait_for_rows(pilot, table)
        assert panel.check_action("squash", ()) is None  # a run of one is no run
        table.move_cursor(row=1, animate=False)
        await pilot.pause()
        assert panel.check_action("squash", ()) is True
        table.move_cursor(row=2, animate=False)  # the merge joins the run
        await pilot.pause()
        assert panel.check_action("squash", ()) is None


# --- Log: commit details ---------------------------------------------------


async def test_details_keys_need_a_file_under_the_cursor(repo):
    # HEAD gets a commit with a subdirectory, so its file tree has both a
    # directory node (nothing to open) and a file leaf
    (repo / "sub").mkdir()
    (repo / "sub" / "c.txt").write_text("nested\n")
    git(repo, "add", "sub")
    git(repo, "commit", "-m", "add nested file")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        details = app.query_one(CommitDetailsPanel)
        tree = details.query_one("#files-tree", Tree)

        def node_where(predicate):
            return next(
                (node for node in tree.root.children if predicate(node.data)), None
            )

        graph_table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, graph_table)
        assert await wait_for(
            pilot, lambda: node_where(lambda data: data is None) is not None
        )
        # cursor on the directory node: nothing to diff, trace, or open
        tree.move_cursor(node_where(lambda data: data is None))
        await pilot.pause()
        assert details.check_action("open_diff", ()) is None
        assert details.check_action("file_history", ()) is None
        assert details.check_action("open_in_explorer", ()) is None
        # cursor on the file leaf: everything applies
        leaf = node_where(lambda data: data is None).children[0]
        assert isinstance(leaf.data, FileChange)
        tree.move_cursor(leaf)
        await pilot.pause()
        assert details.check_action("open_diff", ()) is True
        assert details.check_action("file_history", ()) is True
        assert details.check_action("open_in_explorer", ()) is True


# --- Log: branch tree ------------------------------------------------------


async def test_branch_keys_follow_the_selected_ref(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        assert await wait_for(pilot, lambda: find_node(tree.root, "v0.1") is not None)
        tree.focus()

        # a tag: comparable, but not a branch to rename/delete/rebase/merge
        await reveal(pilot, tree, find_node(tree.root, "v0.1"))
        assert panel.check_action("compare", ()) is True
        assert panel.check_action("checkout", ()) is None
        for action in ("rename_branch", "delete_branch", "rebase", "merge"):
            assert panel.check_action(action, ()) is None

        # the checked-out branch: renameable, but not deletable or a
        # checkout/rebase/merge target
        await reveal(pilot, tree, find_node(tree.root, "main"))
        assert panel.check_action("rename_branch", ()) is True
        assert panel.check_action("checkout", ()) is None
        for action in ("delete_branch", "rebase", "merge"):
            assert panel.check_action(action, ()) is None

        # another local branch: everything applies
        await reveal(pilot, tree, find_node(tree.root, "feature/x"))
        for action in ("checkout", "compare", "rename_branch", "delete_branch",
                       "rebase", "merge"):
            assert panel.check_action(action, ()) is True

        # the HEAD row: nothing to compare with itself or manage
        await reveal(pilot, tree, find_node(tree.root, "HEAD"))
        for action in ("checkout", "compare", "rename_branch", "delete_branch"):
            assert panel.check_action(action, ()) is None

        # non-selection keys stay: new branch works from HEAD, fetch always
        assert panel.check_action("new_branch", ()) is True
        assert panel.check_action("fetch", ()) is True

        # with the filter input focused, every letter is filter text
        panel.query_one("#branch-filter", Input).focus()
        await pilot.pause()
        assert panel.check_action("new_branch", ()) is None
        assert panel.check_action("fetch", ()) is None
