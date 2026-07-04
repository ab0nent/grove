"""The Terminal tab's shell widget: one pty session rendered as a Textual widget.

While the widget is focused it consumes (nearly) every key and writes it to
the shell — including keys that are app bindings elsewhere, like ``1``–``5``
and ``q``, which is why ``GroveApp.check_action`` hides those footer keys
while a terminal has focus. Only two keys are kept for Grove itself, declared
as bindings so the footer shows them: ``ctrl+t`` (new session) and ``ctrl+o``
(leave the shell for the session tab strip, where the usual keys work again).
``ctrl+q`` never reaches the widget at all — it is a priority binding, routed
to the confirmed quit. Like the commit editor, the widget deliberately has no
tooltip: a tooltip popping over the shell would be intrusive.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Input, Static

from grove.term.keys import encode_key
from grove.term.session import TerminalSession
from grove.widgets.footer import GroveFooter

# pyte color names → Rich color names ("brown" is pyte's yellow, and pyte's
# tables really do spell one background name "bfightmagenta")
_COLORS: dict[str, str | None] = {
    "default": None,
    "black": "black",
    "red": "red",
    "green": "green",
    "brown": "yellow",
    "blue": "blue",
    "magenta": "magenta",
    "cyan": "cyan",
    "white": "white",
    "brightblack": "bright_black",
    "brightred": "bright_red",
    "brightgreen": "bright_green",
    "brightbrown": "bright_yellow",
    "brightblue": "bright_blue",
    "brightmagenta": "bright_magenta",
    "bfightmagenta": "bright_magenta",
    "brightcyan": "bright_cyan",
    "brightwhite": "bright_white",
}

_HEX_DIGITS = set("0123456789abcdefABCDEF")
EMPTY_STYLE = Style()


def _color(name: str) -> str | None:
    if name in _COLORS:
        return _COLORS[name]
    if len(name) == 6 and set(name) <= _HEX_DIGITS:
        return f"#{name}"  # pyte reports 256-color and truecolor as bare hex
    return None


@lru_cache(maxsize=4096)
def _style(
    fg: str, bg: str, bold: bool, italics: bool,
    underscore: bool, reverse: bool, strikethrough: bool,
) -> Style:
    return Style(
        color=_color(fg),
        bgcolor=_color(bg),
        bold=bold,
        italic=italics,
        underline=underscore,
        reverse=reverse,
        strike=strikethrough,
    )


class Terminal(Widget, can_focus=True):
    """One live shell session (see the module docstring for the key model)."""

    BINDINGS = [
        Binding("ctrl+t", "new_session", "New session",
                tooltip="Open another terminal session in a new tab"),
        Binding("ctrl+o", "leave", "Leave terminal",
                tooltip="Move focus out of the shell, onto the session tab strip — "
                "the usual Grove keys work again from there"),
    ]

    DEFAULT_CSS = """
    Terminal {
        width: 1fr;
        height: 1fr;
        background: $surface;
    }
    """

    class NewSessionRequest(Message):
        """ctrl+t inside the shell — the view opens another session."""

    class LeaveRequest(Message):
        """ctrl+o inside the shell — the view focuses the session tab strip."""

    class Exited(Message):
        """The shell terminated — the view closes this session's tab."""

        def __init__(self, terminal: Terminal) -> None:
            super().__init__()
            self.terminal = terminal

    def __init__(self, cwd: Path) -> None:
        super().__init__()
        self.cwd = cwd
        self._session: TerminalSession | None = None

    @property
    def session(self) -> TerminalSession | None:
        return self._session

    def on_mount(self) -> None:
        self._session = TerminalSession(
            self.cwd,
            on_update=lambda: self.refresh(),
            on_exit=self._on_session_exit,
        )
        self._sync_size()

    def on_unmount(self) -> None:
        if self._session is not None:
            self._session.close()

    def _on_session_exit(self, status: int) -> None:
        self.post_message(Terminal.Exited(self))

    def on_resize(self, event: events.Resize) -> None:
        self._sync_size()

    def _sync_size(self) -> None:
        size = self.content_size
        if self._session is not None and size.width > 0 and size.height > 0:
            self._session.resize(size.height, size.width)

    def on_focus(self, event: events.Focus) -> None:
        self.refresh()  # show the cursor block

    def on_blur(self, event: events.Blur) -> None:
        self.refresh()  # hide the cursor block

    def action_new_session(self) -> None:
        self.post_message(Terminal.NewSessionRequest())

    def action_leave(self) -> None:
        self.post_message(Terminal.LeaveRequest())

    def on_key(self, event: events.Key) -> None:
        if self._session is None:
            return
        if event.key in ("ctrl+t", "ctrl+o"):
            return  # let the widget's own bindings above handle these
        data = encode_key(event.key, event.character)
        if data is None:
            return  # a key we can't translate bubbles on as usual
        event.stop()
        event.prevent_default()  # keep ancestor bindings (tabs, quit) out of it
        self._session.write(data)

    def on_paste(self, event: events.Paste) -> None:
        if self._session is None:
            return
        event.stop()
        event.prevent_default()
        self._session.paste(event.text)

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        session = self._session
        if session is None or y >= session.screen.lines:
            return Strip.blank(width, EMPTY_STYLE)
        screen = session.screen
        row = screen.buffer[y]
        cursor = screen.cursor
        cursor_x = cursor.x if (self.has_focus and not cursor.hidden and cursor.y == y) else -1
        segments: list[Segment] = []
        run: list[str] = []
        run_style: Style | None = None
        for x in range(screen.columns):
            char = row[x]
            if char.data == "":
                continue  # stub cell after an East Asian wide character
            style = _style(
                char.fg, char.bg, char.bold, char.italics, char.underscore,
                char.reverse != (x == cursor_x),  # cursor shows as reverse video
                char.strikethrough,
            )
            if style is not run_style:  # identity works: _style is lru-cached
                if run:
                    segments.append(Segment("".join(run), run_style))
                run = []
                run_style = style
            run.append(char.data)
        if run:
            segments.append(Segment("".join(run), run_style))
        return Strip(segments).adjust_cell_length(width, EMPTY_STYLE)


class SessionNameModal(ModalScreen[str | None]):
    """Prompt for a terminal session tab name — dismisses with it, or None.

    The name is required: confirming with an empty input does nothing.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True,
                tooltip="Confirm the session name"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without renaming the session"),
    ]

    DEFAULT_CSS = """
    SessionNameModal {
        align: center middle;
        background: $background 60%;
    }
    #session-name-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #session-name-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "Rename session") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="session-name-modal"):
            yield Static(self.summary)
            yield Input(
                value=self.initial, placeholder="Session name",
                tooltip="Session tab name — enter confirms, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#session-name-modal", Vertical).border_title = self.title_text
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_confirm()

    def action_confirm(self) -> None:
        name = self.query_one(Input).value.strip()
        if name:
            self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)
