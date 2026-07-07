"""Modal with a multi-line commit-message editor, prefilled — used by
Edit Message and Squash in the Log tab."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static, TextArea

from grove.widgets.footer import GroveFooter


class MessageModal(ModalScreen[str | None]):
    """Dismisses with the edited message, or None on cancel.

    The message is required: confirming with an empty editor does nothing.
    Enter inserts a newline (commit messages are multi-line), so ``ctrl+s``
    confirms; the bindings are priority so the TextArea can't swallow them.
    """

    BINDINGS = [
        Binding("ctrl+s", "confirm", "Save", priority=True,
                tooltip="Save the edited message"),
        Binding("escape", "cancel", "Cancel", priority=True,
                tooltip="Close without changing the message"),
    ]

    DEFAULT_CSS = """
    MessageModal {
        align: center middle;
        background: $background 60%;
    }
    #message-modal {
        width: 72;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #message-modal TextArea {
        margin-top: 1;
        height: 8;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "Message") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="message-modal"):
            yield Static(self.summary)
            yield TextArea(self.initial)
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#message-modal", Vertical).border_title = self.title_text
        self.query_one(TextArea).focus()

    def action_confirm(self) -> None:
        message = self.query_one(TextArea).text.strip()
        if message:
            self.dismiss(message)

    def action_cancel(self) -> None:
        self.dismiss(None)
