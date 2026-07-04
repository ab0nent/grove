"""Terminal tab: the pure pty session layer and the UI end-to-end."""

import asyncio

from textual.widgets import Static, TabbedContent, TabPane, Tabs

from grove.app import GroveApp
from grove.term.keys import encode_key
from grove.term.session import TerminalSession
from grove.views.terminal_view import TerminalView
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.terminal import SessionNameModal, Terminal


# ---- key encoding -------------------------------------------------------------------


def test_encode_key_printable():
    assert encode_key("a", "a") == b"a"
    assert encode_key("1", "1") == b"1"


def test_encode_key_sequences():
    assert encode_key("enter", "\r") == b"\r"
    assert encode_key("backspace", None) == b"\x7f"
    assert encode_key("up", None) == b"\x1b[A"
    assert encode_key("shift+tab", None) == b"\x1b[Z"


def test_encode_key_ctrl_and_alt():
    assert encode_key("ctrl+c", None) == b"\x03"
    assert encode_key("ctrl+z", None) == b"\x1a"
    assert encode_key("alt+b", None) == b"\x1bb"
    assert encode_key("alt+enter", None) == b"\x1b\r"


def test_encode_key_unknown():
    assert encode_key("ctrl+f37", None) is None


# ---- session layer ------------------------------------------------------------------


async def wait_for(predicate, timeout=10.0, message="condition never became true"):
    for _ in range(int(timeout / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(message)


def has_line(session, expected):
    return any(line.strip() == expected for line in session.screen.display)


async def test_session_runs_shell_and_exits(tmp_path):
    exited = asyncio.Event()
    session = TerminalSession(
        tmp_path, on_update=lambda: None, on_exit=lambda status: exited.set(), shell="/bin/sh"
    )
    session.write(b"echo donezz\n")
    await wait_for(lambda: has_line(session, "donezz"), message=session.text)
    session.write(b"exit\n")
    await asyncio.wait_for(exited.wait(), 10)
    assert session.exit_status == 0


async def test_session_resize_reaches_the_pty(tmp_path):
    session = TerminalSession(
        tmp_path, on_update=lambda: None, on_exit=lambda status: None, shell="/bin/sh"
    )
    session.resize(10, 50)
    assert (session.screen.lines, session.screen.columns) == (10, 50)
    session.write(b"stty size\n")
    await wait_for(lambda: has_line(session, "10 50"), message=session.text)
    session.close()


async def test_session_close_terminates_the_shell(tmp_path):
    exited = asyncio.Event()
    session = TerminalSession(
        tmp_path, on_update=lambda: None, on_exit=lambda status: exited.set(), shell="/bin/sh"
    )
    session.close()
    await asyncio.wait_for(exited.wait(), 10)


# ---- UI -----------------------------------------------------------------------------


async def type_text(pilot, text):
    await pilot.press(*[("space" if ch == " " else ch) for ch in text])


async def open_terminal_tab(app, pilot):
    await pilot.press("5")
    await wait_for(lambda: bool(app.query(Terminal)), message="no session opened")
    await wait_for(lambda: isinstance(app.focused, Terminal), message="shell never focused")
    return app.query_one(Terminal)


async def test_terminal_tab_opens_a_shell_and_keys_reach_it(repo, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = GroveApp(repo)
    async with app.run_test(size=(120, 40)) as pilot:
        terminal = await open_terminal_tab(app, pilot)
        # n/m/x/q/1 are Grove bindings elsewhere — inside the shell they must
        # be typed, not handled (and q must not open the quit prompt)
        await type_text(pilot, "echo nmx q1 zz")
        await pilot.press("enter")
        await wait_for(
            lambda: has_line(terminal.session, "nmx q1 zz"),
            message=terminal.session.text,
        )
        assert len(app.query(Terminal)) == 1
        assert app.query_one(TabbedContent).active == "tab-terminal"
        assert len(app.screen_stack) == 1  # no quit prompt


async def test_terminal_session_management(repo, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = GroveApp(repo)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_terminal_tab(app, pilot)

        # ctrl+t opens a second session and focuses it
        await pilot.press("ctrl+t")
        await wait_for(lambda: len(app.query(Terminal)) == 2, message="second session")
        view = app.query_one(TerminalView)
        tabs = view.query_one("#term-tabs", TabbedContent)
        assert tabs.active == "term-session-2"

        # ctrl+o leaves the shell for the session tab strip
        await pilot.press("ctrl+o")
        await pilot.pause()
        assert isinstance(app.focused, Tabs)

        # m renames the active session through the modal
        await pilot.press("m")
        await pilot.pause()
        assert isinstance(app.screen, SessionNameModal)
        await pilot.press("ctrl+u")  # clear the prefilled name
        await type_text(pilot, "build")
        await pilot.press("enter")
        await pilot.pause()
        assert str(tabs.get_tab("term-session-2").label) == "build"

        # x closes it behind a confirmation
        await pilot.press("x")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("enter")
        await wait_for(lambda: len(app.query(Terminal)) == 1, message="close session")

        # enter moves from the tab strip back into the remaining shell,
        # and exiting the shell closes its tab and shows the placeholder
        await pilot.press("enter")
        await wait_for(lambda: isinstance(app.focused, Terminal), message="enter → shell")
        await type_text(pilot, "exit")
        await pilot.press("enter")
        await wait_for(lambda: not app.query(Terminal), message="exit closes the tab")
        await pilot.pause()
        assert app.query_one("#term-placeholder", Static).display

        # re-activating the tab spawns a fresh session
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("5")
        await wait_for(lambda: bool(app.query(Terminal)), message="respawn on activation")


async def test_check_action_survives_mid_removal_state(repo, monkeypatch):
    """Regression: while a pane is being removed, the tab strip still names it
    but the pane widget is already unmounted; the footer's bindings refresh
    calls check_action → _active_pane in exactly that window, which used to
    escape as NoMatches and crash the app."""
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = GroveApp(repo)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_terminal_tab(app, pilot)
        await pilot.press("ctrl+t")
        await wait_for(lambda: len(app.query(Terminal)) == 2, message="second session")
        view = app.query_one(TerminalView)
        tabs = view.query_one("#term-tabs", TabbedContent)
        # recreate the transient state: pane gone, strip's active id stale
        await tabs.get_pane("term-session-2").remove()
        assert tabs.active == "term-session-2"
        assert view.check_action("rename_session", ()) is None
        assert view._active_pane() is None
        view.focus_session()  # must fall back to the placeholder, not raise


async def test_background_exit_does_not_steal_focus(repo, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = GroveApp(repo)
    async with app.run_test(size=(120, 40)) as pilot:
        terminal = await open_terminal_tab(app, pilot)
        terminal.session.write(b"sleep 1; exit\n")
        # leave the shell (a bare "2" would be typed into it), then switch tabs
        await pilot.press("ctrl+o")
        await pilot.press("2")
        await pilot.pause()
        assert app.query_one(TabbedContent).active == "tab-log"
        await wait_for(lambda: not app.query(Terminal), message="background exit")
        await pilot.pause()
        assert app.query_one(TabbedContent).active == "tab-log"
        assert not isinstance(app.focused, (Terminal, TabPane))
