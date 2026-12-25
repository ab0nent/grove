"""The pending-operation banner shown above the Local Changes file list.

When a merge / pull / cherry-pick / revert / rebase is paused mid-conflict (the
user chose *Resolve* instead of the automatic abort), this strip names the operation
and how many conflicts remain, and offers *Continue* (enabled only once every
conflict is resolved) and *Abort*. It is a pure UI strip — it never touches git
itself; ``ChangesView`` runs the sanctioned ``*_continue`` / ``*_abort``
``GitService`` mutations in response to its messages.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Button, Static

# operation key → present-tense label for the banner
_LABELS = {
    "merge": "Merge in progress",
    "cherry-pick": "Cherry-pick in progress",
    "revert": "Revert in progress",
    "rebase": "Rebase in progress",
}


class ConflictBanner(Horizontal):
    """Docked-top strip for a kept conflict; hidden unless an op is pending."""

    DEFAULT_CSS = """
    ConflictBanner {
        dock: top;
        height: 1;
        width: 100%;
        background: $error 20%;
        display: none;
    }
    ConflictBanner #conflict-banner-text {
        width: 1fr;
        height: 1;
        padding: 0 1;
        content-align: left middle;
    }
    ConflictBanner Button {
        min-width: 12;
        height: 1;
        margin: 0 1 0 0;
    }
    """

    class ContinueRequested(Message):
        pass

    class AbortRequested(Message):
        pass

    def compose(self) -> ComposeResult:
        yield Static("", id="conflict-banner-text")
        # compact: the variants' top/bottom borders would otherwise fill the
        # one-row banner and leave no row for the label
        continue_btn = Button(
            "Continue", id="conflict-continue", variant="success", compact=True
        )
        continue_btn.tooltip = (
            "Conclude the pending operation with a commit (enabled only once "
            "every conflict is resolved; asks to confirm)"
        )
        yield continue_btn
        abort_btn = Button("Abort", id="conflict-abort", variant="error", compact=True)
        abort_btn.tooltip = (
            "Abort the pending operation and restore the pre-operation state "
            "(asks to confirm)"
        )
        yield abort_btn

    def update_state(self, operation: str | None, conflicts: int) -> None:
        """Show/hide and repaint the banner from the current pending state."""
        if operation is None:
            self.display = False
            return
        self.display = True
        label = _LABELS.get(operation, f"{operation} in progress")
        if conflicts:
            detail = f"{conflicts} conflict{'s' if conflicts != 1 else ''} left"
        else:
            detail = "all resolved — ready to continue"
        self.query_one("#conflict-banner-text", Static).update(f"⚠ {label} — {detail}")
        # Continue is only valid with zero conflicts; git would refuse otherwise
        self.query_one("#conflict-continue", Button).disabled = conflicts > 0

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "conflict-continue":
            self.post_message(self.ContinueRequested())
        elif event.button.id == "conflict-abort":
            self.post_message(self.AbortRequested())
