"""Modal prompting for an optional message before `git stash push`."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static
from grove.widgets.footer import GroveFooter


class StashModal(ModalScreen[str | None]):
    """Dismisses with the entered message ("" for none) or None on cancel."""

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "Stash", priority=True,
                tooltip="Stash all local changes with this message"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without stashing"),
    ]

    DEFAULT_CSS = """
    StashModal {
        align: center middle;
        background: $background 60%;
    }
    #stash-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #stash-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str) -> None:
        super().__init__()
        self.summary = summary

    def compose(self) -> ComposeResult:
        with Vertical(id="stash-modal"):
            yield Static(self.summary)
            yield Input(
                placeholder="Stash message (optional)",
                tooltip="Optional message for the new stash — enter stashes, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#stash-modal", Vertical).border_title = "Stash"
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip())

    def action_confirm(self) -> None:
        self.dismiss(self.query_one(Input).value.strip())

    def action_cancel(self) -> None:
        self.dismiss(None)
