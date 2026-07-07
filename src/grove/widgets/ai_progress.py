"""One-line "AI is working" strip: a label plus an animated indeterminate bar.

Ollama's ``/api/generate`` is a single blocking call with no progress signal, so the
bar cannot be determinate — the indeterminate sweep doubles as a spinner. The strip is
hidden until ``start()`` is called and hides again on ``stop()``.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import ProgressBar, Static


class AIProgress(Horizontal):
    """``start()`` shows the strip and returns a token; ``stop(token)`` hides it.

    The token guards against exclusive-worker races: Textual cancels a superseded
    worker *after* its replacement has started, so the old worker's cleanup runs
    while the new request is already in flight — a stale ``stop()`` must not hide
    the bar the new request just showed.
    """

    DEFAULT_CSS = """
    AIProgress {
        height: 1;
        display: none;
    }
    AIProgress #ai-progress-label {
        width: auto;
        margin-right: 1;
        color: $text-muted;
    }
    AIProgress ProgressBar, AIProgress Bar {
        width: 1fr;
    }
    AIProgress Bar > .bar--indeterminate {
        color: $primary;
    }
    """

    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        self._token = 0

    def compose(self) -> ComposeResult:
        # Text() so labels like "[AI] …" aren't eaten as console markup
        yield Static(id="ai-progress-label")
        yield ProgressBar(show_percentage=False, show_eta=False)  # total=None → indeterminate

    def start(self, label: str) -> int:
        self.query_one("#ai-progress-label", Static).update(Text(label))
        self.display = True
        self._token += 1
        return self._token

    def stop(self, token: int) -> None:
        if token == self._token:
            self.display = False
