"""Modal prompting for a new commit date and time (Log tab "Change date")."""

from __future__ import annotations

from datetime import datetime

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.widgets.footer import GroveFooter

DATE_FORMATS = (
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
)


def parse_datetime(value: str) -> datetime | None:
    """Parse the accepted date formats (log-column style or ISO); None if invalid."""
    value = " ".join(value.replace(",", " ").split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


class DateModal(ModalScreen[datetime | None]):
    """Dismisses with the parsed datetime, or None on cancel. The input is
    prefilled with the commit's current author date and the entered value is
    interpreted in that date's timezone — the prefill shows the authored-zone
    wall time, so confirming it unedited must keep the same instant. An
    unparsable value keeps the modal open with a warning instead of dismissing."""

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "Apply", priority=True,
                tooltip="Rewrite the commit with the new date"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without changing the commit"),
    ]

    DEFAULT_CSS = """
    DateModal {
        align: center middle;
        background: $background 60%;
    }
    #date-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #date-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: datetime) -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial

    def compose(self) -> ComposeResult:
        with Vertical(id="date-modal"):
            yield Static(self.summary)
            yield Input(
                value=self.initial.strftime("%d.%m.%Y %H:%M:%S"),
                placeholder="dd.mm.yyyy hh:mm[:ss]",
                tooltip="New commit date as dd.mm.yyyy hh:mm[:ss], in the commit's own "
            "timezone — enter confirms, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#date-modal", Vertical).border_title = "Change Date"
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_confirm()

    def action_confirm(self) -> None:
        when = parse_datetime(self.query_one(Input).value)
        if when is None:
            self.notify(
                "Use dd.mm.yyyy hh:mm[:ss] or yyyy-mm-dd hh:mm[:ss]",
                severity="warning",
                timeout=3,
            )
            return
        self.dismiss(when.replace(tzinfo=self.initial.tzinfo))

    def action_cancel(self) -> None:
        self.dismiss(None)
