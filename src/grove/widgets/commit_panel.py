"""JetBrains-style commit section under the Local Changes file list.

A message editor plus Commit / Commit and Push buttons (and an AI draft
button when AI is enabled). The panel only collects the message and intent;
`ChangesListPanel` owns the target files and runs the actual commit.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, TextArea


class CommitPanel(Vertical):
    """Emits ``CommitRequested`` / ``GenerateRequested``; never touches git itself."""

    BINDINGS = [
        # priority: a focused TextArea would otherwise swallow the chords
        Binding("ctrl+s", "commit", "Commit", priority=True,
                tooltip="Commit the marked files with this message"),
        Binding("ctrl+g", "generate", "[AI] Generate", priority=True,
                tooltip="Draft a commit message with AI from the marked files' diff"),
        Binding("escape", "leave", "Back to files", priority=True,
                tooltip="Return focus to the file list"),
    ]

    DEFAULT_CSS = """
    CommitPanel {
        height: auto;
        border-top: solid $primary 30%;
    }
    CommitPanel TextArea {
        height: 5;
        background: $surface;
    }
    CommitPanel #commit-buttons {
        height: 1;
        margin-top: 1;
    }
    CommitPanel Button {
        margin-right: 1;
        min-width: 0; /* Button's default min-width: 16 pads compact labels */
    }
    CommitPanel #commit-generate {
        dock: right;
        margin-right: 0;
    }
    """

    class CommitRequested(Message):
        def __init__(self, message: str, push: bool) -> None:
            self.message = message
            self.push = push
            super().__init__()

    class GenerateRequested(Message):
        pass

    def compose(self) -> ComposeResult:
        yield TextArea(placeholder="Commit Message", id="commit-message")
        with Horizontal(id="commit-buttons"):
            yield Button(
                "Commit", id="commit-button", compact=True,
                tooltip="Commit the marked files (ctrl+s)",
            )
            yield Button(
                "Commit and Push", id="commit-push-button", compact=True,
                tooltip="Commit the marked files, then push the current branch",
            )
            yield Button(
                # \[ — button labels parse markup, a bare [AI] would be eaten as a tag
                r"\[AI] Generate message", id="commit-generate", compact=True,
                tooltip="Draft message with AI (ctrl+g)",
            )

    def on_mount(self) -> None:
        self.refresh_ai_gate()

    def refresh_ai_gate(self) -> None:
        """Show the AI draft button only while AI is enabled and healthy."""
        from textual.css.query import NoMatches

        try:
            self.query_one("#commit-generate", Button).display = self.app.ai_available
        except NoMatches:
            pass  # children not composed yet; on_mount applies the gate again
        self.refresh_bindings()  # the ctrl+g footer key follows the same gate

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "generate" and not self.app.ai_available:
            return None  # hide the footer key while AI is off
        return True

    @property
    def message(self) -> str:
        return self.query_one(TextArea).text.strip()

    def clear_message(self) -> None:
        self.query_one(TextArea).text = ""

    def set_message(self, message: str) -> None:
        self.query_one(TextArea).text = message

    def focus_message(self) -> None:
        self.query_one(TextArea).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "commit-button":
            self.action_commit()
        elif event.button.id == "commit-push-button":
            self._request(push=True)
        elif event.button.id == "commit-generate":
            self.action_generate()

    def action_commit(self) -> None:
        self._request(push=False)

    def _request(self, *, push: bool) -> None:
        # the message is required: git refuses empty commit messages anyway
        if self.message:
            self.post_message(self.CommitRequested(self.message, push))

    def action_generate(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        self.post_message(self.GenerateRequested())

    def action_leave(self) -> None:
        from textual.widgets import DataTable

        # the sibling file table inside the same ChangesListPanel — not
        # screen-wide, which would match another tab's hidden DataTable
        if self.parent is not None:
            self.parent.query_one(DataTable).focus()
