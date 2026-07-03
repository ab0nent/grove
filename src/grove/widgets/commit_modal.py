"""Modal prompting for a required message before `git commit`."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.widgets.footer import GroveFooter


class CommitModal(ModalScreen[str | None]):
    """Dismisses with the commit message, or None on cancel.

    Unlike StashModal the message is required: confirming with an empty
    input does nothing (git refuses empty commit messages anyway).
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "Commit", priority=True),
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    CommitModal {
        align: center middle;
        background: $background 60%;
    }
    #commit-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #commit-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str) -> None:
        super().__init__()
        self.summary = summary

    def compose(self) -> ComposeResult:
        with Vertical(id="commit-modal"):
            yield Static(self.summary)
            yield Input(placeholder="Commit message (required)")
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#commit-modal", Vertical).border_title = "Commit"
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_confirm()

    def action_confirm(self) -> None:
        message = self.query_one(Input).value.strip()
        if message:
            self.dismiss(message)

    def action_cancel(self) -> None:
        self.dismiss(None)
