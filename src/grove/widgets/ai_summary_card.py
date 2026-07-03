"""AI commit-summary card, docked below the commit metadata in Commit Details.

Hidden until a summary is requested; while the request is in flight it shows the
shared ``AIProgress`` strip, and the summary text replaces the strip when the
response lands. The ✕ control closes the card.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Static

from grove.widgets.ai_progress import AIProgress


class _SummaryClose(Static):
    """The card's ✕ control. An unqualified link action resolves against the
    widget that rendered it, so the handler lives here and walks up to the card —
    keeping each card's ✕ scoped to itself (there is one card per tab)."""

    def action_dismiss(self) -> None:
        self.query_ancestor(AISummaryCard).dismiss_card()


class AISummaryCard(Vertical):
    """``start()`` shows the card with a progress bar and returns a token;
    ``show(token, text)`` swaps the bar for the result, ``cancel(token)`` hides the
    card. Like ``AIProgress``, the token keeps a superseded exclusive worker's
    cleanup from touching the card its replacement is already using.
    """

    DEFAULT_CSS = """
    AISummaryCard {
        display: none;
        height: auto;
        padding: 0 1;
        border: round $primary 60%;
        border-title-color: $text;
    }
    AISummaryCard #ai-summary-header {
        height: 1;
    }
    AISummaryCard #ai-summary-title {
        width: 1fr;
        text-style: bold;
        color: #c678dd;
    }
    AISummaryCard #ai-summary-close {
        width: auto;
        color: $text-muted;
    }
    AISummaryCard #ai-summary-close:hover {
        color: $text;
    }
    AISummaryCard #ai-summary-body {
        height: auto;
        max-height: 10;
        scrollbar-size-vertical: 1;
    }
    AISummaryCard #ai-summary-text {
        color: #c678dd;
        text-style: italic;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._token = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="ai-summary-header"):
            yield Static(id="ai-summary-title")
            close = _SummaryClose("[@click=dismiss]✕[/] ", id="ai-summary-close")
            close.tooltip = "Close this AI summary card"
            yield close
        yield AIProgress()
        with VerticalScroll(id="ai-summary-body"):
            yield Static(id="ai-summary-text")

    def on_mount(self) -> None:
        # border titles parse console markup, so [AI] needs the escape
        self.border_title = r"\[AI] Summary"

    def start(self, title: str, progress_label: str) -> int:
        """Show the card in its "working" state and return a token for the caller."""
        self._token += 1
        self.query_one("#ai-summary-title", Static).update(Text(title))
        self.query_one("#ai-summary-text", Static).update("")
        self.query_one("#ai-summary-body", VerticalScroll).display = False
        self.query_one(AIProgress).start(progress_label)
        self.display = True
        return self._token

    def show(self, token: int, text: str) -> None:
        """Swap the progress bar for the summary text (stale tokens are ignored)."""
        if token != self._token:
            return
        # the card's own token already guards against stale workers, so the
        # embedded strip can be hidden directly instead of via its stop() token
        self.query_one(AIProgress).display = False
        self.query_one("#ai-summary-text", Static).update(Text(text))
        self.query_one("#ai-summary-body", VerticalScroll).display = True

    def cancel(self, token: int) -> None:
        """Hide the card after a failed request (stale tokens are ignored)."""
        if token == self._token:
            self.dismiss_card()

    def dismiss_card(self) -> None:
        """Hide unconditionally — the ✕ control routes here."""
        self.display = False
