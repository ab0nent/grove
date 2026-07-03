"""Modal prompting for a branch name — used by New Branch and Rename."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.widgets.footer import GroveFooter


class BranchNameModal(ModalScreen[str | None]):
    """Dismisses with the entered branch name, or None on cancel.

    The name is required: confirming with an empty input does nothing.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True),
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    BranchNameModal {
        align: center middle;
        background: $background 60%;
    }
    #branch-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #branch-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "Branch") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="branch-modal"):
            yield Static(self.summary)
            yield Input(value=self.initial, placeholder="Branch name")
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#branch-modal", Vertical).border_title = self.title_text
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
