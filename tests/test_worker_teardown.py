"""Workers must survive their view's children being pruned mid-flight.

A ``@work`` worker typically awaits a git call and then updates widgets. App
teardown — and any in-place pane reload — can remove a container's children
while the container itself stays mounted, so ``self.is_mounted`` is still True
but ``query_one`` raises ``NoMatches`` from the worker, surfacing as
``WorkerFailed`` and failing whatever test happens to be tearing down. These
tests prune the children *before* the worker reaches its DOM burst and assert
it bails quietly instead of raising. Without the guards in the workers, the
``pilot.pause`` after firing the worker re-raises the ``WorkerFailed``.
"""

from textual.widgets import DataTable, TabbedContent
from textual.widgets._tabbed_content import ContentTabs

from grove.app import GroveApp
from grove.git.service import GitService
from grove.widgets.commit_graph import CommitGraphPanel


def make_dirty(repo):
    (repo / "a.txt").write_text("one\nmore\nedited\n")
    (repo / "new.txt").write_text("untracked\n")


async def test_refresh_stashes_survives_pruned_children(repo):
    make_dirty(repo)
    await GitService(repo).stash_push(message="wip")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        view = app.query_one("StashView")
        # prune the child the worker will query, then re-fire the worker: it
        # awaits git.stashes() and then hits the (now-missing) #stash-list
        await view.query_one("#stash-list").remove()
        view.refresh_stashes()
        await pilot.pause(0.2)  # re-raises WorkerFailed without the guard
        assert view.is_mounted


async def test_show_files_survives_pruned_children(repo):
    make_dirty(repo)
    await GitService(repo).stash_push(message="wip")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("5")  # Stash tab, so the stash list loads
        await pilot.pause(0.3)
        view = app.query_one("StashView")
        assert view._stashes  # a stash is present to load files for
        await view.query_one("#stash-files").remove()
        view._show_files(view._stashes[0])
        await pilot.pause(0.2)  # re-raises WorkerFailed without the guard
        assert view.is_mounted


async def test_commit_graph_load_more_survives_pruned_children(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        graph = app.query_one(CommitGraphPanel)
        await graph.query_one(DataTable).remove()
        graph._exhausted = False  # let load_more reach its DOM burst again
        graph.load_more()
        await pilot.pause(0.2)  # re-raises WorkerFailed without the guard
        assert graph.is_mounted


async def test_update_badges_survives_pruned_tab_strip(repo):
    # TabbedContent stays mounted while its ContentTabs child is pruned, so
    # get_tab (-> get_child_by_type(ContentTabs)) raises NoMatches — the badge
    # worker must swallow that, not crash. Calling _update_badges directly
    # reproduces the raise the guard prevents.
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        tabs = app.query_one(TabbedContent)
        await tabs.get_child_by_type(ContentTabs).remove()
        app._update_badges(3, 2)  # raises NoMatches without the widened guard
        assert app.query_one(TabbedContent) is tabs
