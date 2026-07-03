"""Modal prompting for an optional message before `git stash push`.

When AI is enabled and healthy, `ctrl+g` (an `[AI] Generate` footer key) drafts the
message from the diff of the files about to be stashed, showing the shared
``AIProgress`` strip while the request is in flight — the user still edits and
confirms it, so nothing is stashed without an explicit enter.
"""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.git.models import WorkingChange
from grove.git.service import GitError
from grove.widgets.ai_progress import AIProgress
from grove.widgets.footer import GroveFooter


class StashModal(ModalScreen[str | None]):
    """Dismisses with the entered message ("" for none) or None on cancel."""

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "Stash", priority=True,
                tooltip="Stash all local changes with this message"),
        Binding("ctrl+g", "generate", "[AI] Generate", priority=True,
                tooltip="Draft a stash message with AI from the diff of the files "
                        "being stashed"),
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
    #stash-modal AIProgress {
        margin-top: 1;
    }
    """

    def __init__(self, summary: str, changes: list[WorkingChange] | None = None) -> None:
        super().__init__()
        self.summary = summary
        self.changes = changes or []

    def compose(self) -> ComposeResult:
        with Vertical(id="stash-modal"):
            yield Static(self.summary)
            yield Input(
                placeholder="Stash message (optional)",
                tooltip="Optional message for the new stash — enter stashes, esc cancels",
            )
            yield AIProgress()
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#stash-modal", Vertical).border_title = "Stash"
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip())

    def action_confirm(self) -> None:
        self.dismiss(self.query_one(Input).value.strip())

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "generate" and not self.app.ai_available:
            return None  # hide the footer key while AI is off
        return True

    def action_generate(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        if self.changes:
            self._generate(self.changes)

    @work(exclusive=True, group="ai-stash-message")
    async def _generate(self, changes: list[WorkingChange]) -> None:
        from grove.ai import AIError

        progress = self.query_one(AIProgress)
        token = progress.start("[AI] Drafting a stash message")
        try:
            diff = await self.app.git.combined_working_diff(changes)
            message = await self.app.ai.summarize_changes(diff)
        except (GitError, AIError) as error:
            self.notify(str(error), severity="error", title="AI")
            return
        finally:
            progress.stop(token)
        if message:
            # drafted only: the user still edits and explicitly confirms it
            self.query_one(Input).value = message

    def action_cancel(self) -> None:
        self.dismiss(None)
