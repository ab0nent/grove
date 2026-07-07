"""Generic yes/no confirmation modal for destructive actions."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static
from grove.widgets.footer import GroveFooter


class ConfirmModal(ModalScreen[bool]):
    """Dismisses True on confirm, False on cancel."""

    BINDINGS = [
        Binding("enter", "confirm", "Confirm",
                tooltip="Confirm and run the action"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without doing anything"),
    ]

    DEFAULT_CSS = """
    ConfirmModal {
        align: center middle;
        background: $background 60%;
    }
    #confirm-modal {
        width: 60;
        height: auto;
        border: round $error;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    """

    def __init__(self, summary: str, *, title: str = "Confirm") -> None:
        super().__init__()
        self.summary = summary
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-modal"):
            yield Static(self.summary)
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#confirm-modal", Vertical).border_title = self.title_text

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)
