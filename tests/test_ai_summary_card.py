"""AI summaries land in the card below the panel content: the `g` key works from
the commit graph (delegating to the details panel), from Local Changes, and from
the Stash tab, shows progress inside the card, and the ✕ control closes it."""

import asyncio

from textual.widgets import DataTable, Static

from grove.app import GroveApp
from grove.widgets.ai_progress import AIProgress
from grove.widgets.ai_summary_card import AISummaryCard
from grove.widgets.commit_details import CommitDetailsPanel
from grove.widgets.commit_graph import CommitGraphPanel


async def wait_for_rows(pilot, table):
    for _ in range(50):
        if table.row_count:
            return
        await pilot.pause(0.05)
    raise AssertionError("commit table never populated")


async def test_summarize_from_graph_shows_card_with_progress(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        card = app.query_one(CommitDetailsPanel).query_one(AISummaryCard)
        assert card.display is False  # hidden until a summary is requested

        app.ai_available = True
        release = asyncio.Event()

        async def slow_summarize(subject: str, diff: str) -> str:
            await release.wait()
            return "One concise summary."

        app.ai.summarize_commit = slow_summarize
        assert table.has_focus  # startup focus is on the graph, not the details pane
        await pilot.press("g")
        await pilot.pause(0.2)
        assert card.display is True
        assert card.query_one(AIProgress).display is True  # bar while in flight

        release.set()
        await pilot.pause(0.3)
        assert card.query_one(AIProgress).display is False
        text = str(card.query_one("#ai-summary-text", Static).render())
        assert "One concise summary." in text

        # closing and pressing g again reopens the card from the cache, no new call
        app.ai.summarize_commit = None  # would raise if called again
        card.dismiss_card()
        assert card.display is False
        await pilot.press("g")
        await pilot.pause(0.2)
        assert card.display is True
        assert "One concise summary." in str(card.query_one("#ai-summary-text", Static).render())


async def test_summarize_inert_and_hidden_without_ai(repo, monkeypatch, tmp_path):
    from textual.widgets._footer import FooterKey

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # fresh config: AI off
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        assert app.ai_available is False

        called = False

        async def boom(subject: str, diff: str) -> str:
            nonlocal called
            called = True
            return "nope"

        app.ai.summarize_commit = boom
        await pilot.press("g")
        await pilot.pause(0.2)
        assert called is False  # gated out before any AI call
        assert app.query_one(CommitDetailsPanel).query_one(AISummaryCard).display is False
        assert not [k for k in app.query(FooterKey) if k.action == "summarize"]


async def test_card_sits_below_commit_details_and_closes(repo):
    from grove.widgets.ai_summary_card import _SummaryClose

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        app.ai_available = True

        async def summarize(subject: str, diff: str) -> str:
            return "Summary."

        app.ai.summarize_commit = summarize
        await pilot.press("g")
        await pilot.pause(0.3)
        panel = app.query_one(CommitDetailsPanel)
        card = panel.query_one(AISummaryCard)
        assert card.display is True

        # the card sits under the metadata section, inside the details panel
        meta = app.query_one("#commit-meta-scroll")
        assert card.region.y >= meta.region.bottom
        assert card.region.bottom <= panel.region.bottom

        card.query_one(_SummaryClose).action_dismiss()  # what the ✕ link fires
        assert card.display is False


async def test_stash_summary_lands_in_stash_card(repo):
    from grove.git.service import GitService
    from grove.views.stash_view import StashView

    (repo / "a.txt").write_text("one\nmore\nstash me\n")
    await GitService(repo).stash_push(message="wip thing")

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("5")  # Stash tab
        view = app.query_one(StashView)
        await wait_for_rows(pilot, view.query_one("#stash-list", DataTable))
        card = view.query_one(AISummaryCard)
        assert card.display is False

        app.ai_available = True
        release = asyncio.Event()

        async def slow_summarize(diff: str) -> str:
            assert "stash me" in diff
            await release.wait()
            return "Stashes an edit to a.txt."

        app.ai.summarize_changes = slow_summarize
        await pilot.press("g")
        await pilot.pause(0.2)
        assert card.display is True
        assert card.query_one(AIProgress).display is True  # bar while in flight

        release.set()
        await pilot.pause(0.3)
        assert card.query_one(AIProgress).display is False
        text = str(card.query_one("#ai-summary-text", Static).render())
        assert "Stashes an edit to a.txt." in text

        # closing and pressing g again reopens the card from the cache, no new call
        app.ai.summarize_changes = None  # would raise if called again
        card.dismiss_card()
        await pilot.press("g")
        await pilot.pause(0.2)
        assert card.display is True
        assert "Stashes an edit to a.txt." in str(
            card.query_one("#ai-summary-text", Static).render()
        )


async def test_working_tree_summary_lands_in_changes_card(repo):
    from grove.views.changes_view import ChangesView
    from grove.widgets.changes_list import ChangesListPanel
    from grove.widgets.commit_panel import CommitPanel

    (repo / "a.txt").write_text("edited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("1")  # Local Changes
        panel = app.query_one(ChangesListPanel)
        for _ in range(50):
            if panel._changes:
                break
            await pilot.pause(0.05)
        card = panel.query_one(AISummaryCard)
        assert card.display is False

        app.ai_available = True
        release = asyncio.Event()

        async def slow_summarize(diff: str) -> str:
            await release.wait()
            return "The working tree edits a.txt."

        app.ai.summarize_changes = slow_summarize
        app.query_one(ChangesView).action_summarize()
        await pilot.pause(0.2)
        assert card.display is True
        assert card.query_one(AIProgress).display is True

        release.set()
        await pilot.pause(0.3)
        assert card.query_one(AIProgress).display is False
        text = str(card.query_one("#ai-summary-text", Static).render())
        assert "The working tree edits a.txt." in text
        # below the commit section, at the bottom of the changes panel
        commit_panel = panel.query_one(CommitPanel)
        assert card.region.y >= commit_panel.region.bottom
