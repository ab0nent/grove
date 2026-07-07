"""The Local Changes picker for moving a file into a changelist.

A small modal listing the existing changelists plus a "New changelist…" entry;
it dismisses with the chosen name, the :data:`ChangelistPickerModal.NEW`
sentinel (the caller then prompts for a name), or ``None`` on cancel. Pure UI —
it never touches git; changelists are Grove-local state (see :mod:`grove.state`).
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from grove.widgets.footer import GroveFooter

_NEW_LABEL = "＋ New changelist…"


class ChangelistPickerModal(ModalScreen[str | None]):
    """Pick a changelist to move the file into — an existing one or a new one."""

    # sentinel dismissed when the user chooses "New changelist…"
    NEW = "\x00new"

    BINDINGS = [
        # priority: keep enter in the footer over the OptionList's own binding
        Binding("enter", "choose", "Move", priority=True,
                tooltip="Move the file into the highlighted changelist"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without moving the file"),
    ]

    DEFAULT_CSS = """
    ChangelistPickerModal {
        align: center middle;
        background: $background 60%;
    }
    #changelist-picker {
        width: 60;
        height: auto;
        max-height: 80%;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #changelist-picker OptionList {
        margin-top: 1;
        background: $surface;
    }
    """

    def __init__(self, names: list[str], current: str) -> None:
        super().__init__()
        self._names = names
        self._current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="changelist-picker"):
            yield Static("Move to changelist:")
            options = [
                Option(f"{name}  (current)" if name == self._current else name, id=name)
                for name in self._names
            ]
            options.append(Option(_NEW_LABEL, id=self.NEW))
            picker = OptionList(*options, id="changelist-options")
            picker.tooltip = (
                "Pick a changelist to move the file into — enter chooses, "
                "esc cancels; the last entry creates a new one"
            )
            yield picker
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#changelist-picker", Vertical).border_title = "Move to changelist"
        picker = self.query_one(OptionList)
        picker.highlighted = 0
        picker.focus()

    def action_choose(self) -> None:
        picker = self.query_one(OptionList)
        index = picker.highlighted
        if index is None:
            return
        self.dismiss(picker.get_option_at_index(index).id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)
