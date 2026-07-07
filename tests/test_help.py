"""The `?` help overlay and the command-palette system commands."""

from textual.widgets import Input

from grove.app import GroveApp
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.help_screen import HelpScreen


async def _wait_for(pilot, predicate, tries=50):
    for _ in range(tries):
        if predicate():
            return True
        await pilot.pause(0.1)
    return predicate()


def _help_text(app) -> str:
    """A searchable dump of the help overlay's grouped bindings (the data the
    body Statics are rendered from)."""
    screen = app.screen
    assert isinstance(screen, HelpScreen)
    parts: list[str] = []
    for name, rows in screen.groups.items():
        parts.append(name)
        for key, desc, tooltip in rows:
            parts.extend((key, desc, tooltip))
    return "\n".join(parts)


async def test_help_overlay_lists_active_keys(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("question_mark")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, HelpScreen))
        text = _help_text(app)
        # a well-known global binding and a footer-hidden tab number both show
        assert "Quit" in text
        assert "Log" in text  # the "2" tab switch description


async def test_help_overlay_closes_on_escape(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("question_mark")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, HelpScreen))
        await pilot.press("escape")
        assert await _wait_for(pilot, lambda: not isinstance(app.screen, HelpScreen))


async def test_help_key_ignored_while_typing_in_search(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")  # Log tab
        # focus the log search input, which consumes printable keys
        panel = app.query_one(CommitGraphPanel)
        panel.action_focus_search()
        assert await _wait_for(pilot, lambda: isinstance(app.focused, Input))
        await pilot.press("question_mark")
        await pilot.pause(0.2)
        # the input swallowed '?', so no overlay opened and the char was typed
        assert not isinstance(app.screen, HelpScreen)
        assert "?" in app.focused.value


async def test_help_no_ops_over_a_modal(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("question_mark")
        assert await _wait_for(pilot, lambda: isinstance(app.screen, HelpScreen))
        # pressing ? again (now a modal is up) must not stack a second overlay
        app.action_help()
        await pilot.pause(0.1)
        assert len(app.screen_stack) == 2  # base + one HelpScreen


async def test_command_palette_has_grove_commands(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        titles = {cmd.title for cmd in app.get_system_commands(app.screen)}
        assert "Go to: Stash" in titles
        assert "Cycle theme" in titles
        assert "Help" in titles
        assert "Quit" in titles
        # the confirmed quit replaces Textual's unconfirmed one
        quit_cmds = [c for c in app.get_system_commands(app.screen) if c.title == "Quit"]
        assert len(quit_cmds) == 1
        assert quit_cmds[0].callback == app.action_confirm_quit


async def test_command_palette_order(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        titles = [cmd.title for cmd in app.get_system_commands(app.screen)]
        # Cycle theme sits directly under Theme
        assert titles.index("Cycle theme") == titles.index("Theme") + 1
        # the Go to: tab switches are grouped, in tab order
        gotos = [t for t in titles if t.startswith("Go to:")]
        assert gotos == [
            "Go to: Local Changes",
            "Go to: Log",
            "Go to: Explorer",
            "Go to: Terminal",
            "Go to: Stash",
            "Go to: AI",
        ]
        # Quit is last, right after the Go to: block
        assert titles[-1] == "Quit"
        assert titles[-1 - len(gotos):-1] == gotos
