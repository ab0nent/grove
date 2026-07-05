"""The Explorer tab's name prompt for new files, new folders, and renames."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.widgets.footer import GroveFooter


class FileNameModal(ModalScreen[str | None]):
    """Prompt for a file name — dismisses with it, or None on cancel.

    The name is required: confirming with an empty input does nothing.
    Like the branch and session name modals, the prompt itself is the
    confirmation for the operation it drives.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True,
                tooltip="Confirm the file name"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without touching any file"),
    ]

    DEFAULT_CSS = """
    FileNameModal {
        align: center middle;
        background: $background 60%;
    }
    #file-name-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #file-name-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "File name",
                 placeholder: str = "File name") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title
        self.placeholder = placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="file-name-modal"):
            yield Static(self.summary)
            yield Input(
                value=self.initial, placeholder=self.placeholder,
                tooltip="The name, optionally with subdirectories — "
                "enter confirms, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#file-name-modal", Vertical).border_title = self.title_text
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
