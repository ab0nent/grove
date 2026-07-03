"""Modal prompting for a branch name — used by New Branch and Rename."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from grove.ai import AIError
from grove.widgets.ai_progress import AIProgress
from grove.widgets.footer import GroveFooter


class BranchNameModal(ModalScreen[str | None]):
    """Dismisses with the entered branch name, or None on cancel.

    The name is required: confirming with an empty input does nothing.

    When AI is enabled and healthy, `ctrl+g` turns whatever is typed in the input into
    a kebab-case branch-name suggestion (treating the text as a rough intent).
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True,
                tooltip="Confirm the branch name"),
        Binding("ctrl+g", "suggest", "[AI] Suggest", priority=True,
                tooltip="Suggest a branch name with AI from what you typed"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without touching any branch"),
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
    #branch-modal AIProgress {
        margin-top: 1;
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
            yield Input(
                value=self.initial, placeholder="Branch name",
                tooltip="Branch name — enter confirms, esc cancels",
            )
            yield AIProgress()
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

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "suggest" and not self.app.ai_available:
            return None  # hide the footer key while AI is off
        return True

    def action_suggest(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        intent = self.query_one(Input).value.strip()
        if not intent:
            self.notify("Type a short description first, then press ctrl+g", timeout=3)
            return
        self._suggest(intent)

    @work(exclusive=True, group="ai-branch")
    async def _suggest(self, intent: str) -> None:
        progress = self.query_one(AIProgress)
        token = progress.start("[AI] Suggesting a branch name")
        try:
            name = await self.app.ai.suggest_branch_name(intent)
        except AIError as error:
            self.notify(str(error), severity="error", title="AI")
            return
        finally:
            progress.stop(token)
        if name:
            self.query_one(Input).value = name

    def action_cancel(self) -> None:
        self.dismiss(None)
