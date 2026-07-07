"""Per-file conflict-resolution picker for the Local Changes tab.

A small modal offering the sanctioned ways to resolve one conflicted (``U``)
file: accept our side, accept their side, open it in the Explorer editor to fix
the markers by hand, or mark it resolved after editing. It dismisses with the
chosen action key (``"ours"`` / ``"theirs"`` / ``"edit"`` / ``"mark"``) or
``None`` on cancel — the caller (``ChangesListPanel``) runs the matching
sanctioned ``GitService`` mutation, all of which are restricted to conflicted
paths.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from grove.widgets.footer import GroveFooter

# option id → (label, tooltip-ish detail)
_OPTIONS = [
    ("ours", "Accept ours — keep this branch's version"),
    ("theirs", "Accept theirs — take the incoming version"),
    ("edit", "Edit in Explorer — resolve the markers by hand"),
    ("mark", "Mark resolved — I've already edited it"),
]


class ResolveModal(ModalScreen[str | None]):
    """Pick how to resolve one conflicted file; dismisses with the action key."""

    BINDINGS = [
        # priority: keep enter in the footer over the OptionList's own binding
        Binding("enter", "choose", "Choose", priority=True,
                tooltip="Resolve the file the highlighted way"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without resolving the file"),
    ]

    DEFAULT_CSS = """
    ResolveModal {
        align: center middle;
        background: $background 60%;
    }
    #resolve-picker {
        width: 64;
        height: auto;
        max-height: 80%;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #resolve-picker OptionList {
        margin-top: 1;
        background: $surface;
    }
    """

    def __init__(self, path: str) -> None:
        super().__init__()
        self._path = path

    def compose(self) -> ComposeResult:
        with Vertical(id="resolve-picker"):
            yield Static(f"Resolve {self._path}:")
            picker = OptionList(
                *(Option(label, id=key) for key, label in _OPTIONS),
                id="resolve-options",
            )
            picker.tooltip = (
                "Pick how to resolve the conflict — ours/theirs write the "
                "chosen side, edit opens it in the Explorer, mark records a "
                "hand-edit as resolved; enter chooses, esc cancels"
            )
            yield picker
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#resolve-picker", Vertical).border_title = "Resolve conflict"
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
