"""AI tab: opt-in Ollama integration.

A checkbox enables it, an input holds the endpoint address, and the model is a
dropdown fed by the health check's ``/api/tags`` probe, so the user picks from the
models actually pulled on the server. A status line reflects the automatic health
check, and a docs line links to the Ollama install/quickstart pages. Pressing enter
in the address field, toggling the checkbox, picking a model, or pressing the Apply
button beside the address persists the config and re-checks — the app owns the
``GroveConfig`` and the health worker; this view is just the form. When enabled and healthy, the four AI features
(commit message, commit/changes summaries, branch-name suggestion) light up
elsewhere in the app.
"""

from __future__ import annotations

from dataclasses import replace

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Checkbox, Input, Select, Static

from grove.ai.service import is_local_url, ollama_url_error
from grove.config import GroveConfig
from grove.ui import theme

_DOCS_URLS = {
    "install": "https://ollama.com/download",
    "models": "https://docs.ollama.com/quickstart",
}


class _DocsLinks(Static):
    """The docs line. Its unqualified ``@click=open_docs(...)`` link actions resolve
    against the widget that rendered the text — this one — so the action must live
    here, not on the view (same pattern as the summary cards' ✕ control)."""

    def action_open_docs(self, page: str) -> None:
        self.app.open_url(_DOCS_URLS[page])


class AIView(Vertical):
    def compose(self) -> ComposeResult:
        config: GroveConfig = self.app.config
        options, current = self._model_options()
        with Vertical(id="ai-form"):
            yield Static(
                "Use a local Ollama model to draft commit messages, summarize commits "
                "and working-tree changes, and suggest branch names. Diffs are sent to "
                "the address below — keep it local unless you intend otherwise. "
                "Press enter in a field or press Apply.",
                id="ai-help",
            )
            docs = _DocsLinks(
                "New to Ollama? [@click=open_docs('install')]Install Ollama[/] · "
                "[@click=open_docs('models')]Download and run a model[/]",
                id="ai-docs",
            )
            docs.tooltip = (
                "Open the Ollama documentation in your browser — how to install "
                "Ollama and how to pull and run a model"
            )
            yield docs
            yield Checkbox(
                "Use Ollama", value=config.ai_enabled, id="ollama-enabled",
                tooltip="Enable AI assistance via a local Ollama server",
            )
            yield Static("Address", classes="ai-label")
            with Horizontal(id="ai-address-row"):
                yield Input(
                    value=config.ollama_url, placeholder="http://localhost:11434",
                    id="ollama-url",
                    tooltip="Ollama server address — diffs are sent here, keep it local",
                )
                yield Button(
                    "Apply", id="ai-apply",
                    tooltip="Apply these settings and re-check the Ollama connection — "
                            "same as pressing enter in a field",
                )
            yield Static("Model", classes="ai-label")
            yield Select(
                options, value=current, allow_blank=False, id="ollama-model",
                tooltip="Ollama model used for drafts and summaries — pick from the "
                        "models the server reports as pulled",
            )
            yield Static("", id="ai-status")

    def on_mount(self) -> None:
        self.query_one("#ai-form", Vertical).border_title = "AI"
        self.render_status()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self._apply()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._apply()

    def on_select_changed(self, event: Select.Changed) -> None:
        event.stop()
        # only user picks apply — programmatic repopulation is prevent()ed, and
        # this guard also skips the initial-value event on mount
        if event.value != self.app.config.ollama_model:
            self._apply()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ai-apply":
            self._apply()

    def _apply(self) -> None:
        model = self.query_one("#ollama-model", Select).value
        url = self.query_one("#ollama-url", Input).value.strip() or GroveConfig.ollama_url
        # diffs are POSTed to this address — refuse anything that isn't a
        # plain http(s) URL before it can be saved or probed
        error = ollama_url_error(url)
        if error is not None:
            self.notify(error, severity="error", title="AI")
            return
        # replace(), not GroveConfig(): this form only owns the AI fields, and
        # rebuilding from scratch would silently reset every other setting
        # (e.g. nerd_font_icons) to its default on save
        config = replace(
            self.app.config,
            ai_enabled=self.query_one("#ollama-enabled", Checkbox).value,
            ollama_url=url,
            ollama_model=model if isinstance(model, str) and model else GroveConfig.ollama_model,
        )
        self.app.apply_ai_config(config)
        if config.ai_enabled and not is_local_url(url):
            self.notify(
                "This address is not local — diffs of your code will be sent "
                "to it over the network",
                severity="warning", title="AI",
            )

    def _model_options(self) -> tuple[list[tuple[str, str]], str]:
        """Dropdown options: the models the last health check saw on the server,
        with the configured model kept selectable (flagged) even when absent, so an
        unreachable server or an unpulled model never blanks the selection."""
        current = self.app.config.ollama_model
        names = list(self.app.ai_models)
        if ":" not in current and f"{current}:latest" in names:
            current = f"{current}:latest"  # Ollama stores an omitted tag as :latest
        options: list[tuple[str, str]] = [(name, name) for name in names]
        if current not in names:
            label = f"{current} — not pulled" if names else current
            options.insert(0, (label, current))
        return options, current

    def _refresh_models(self) -> None:
        """Repopulate the model dropdown from the latest health check."""
        select = self.query_one("#ollama-model", Select)
        options, current = self._model_options()
        with self.prevent(Select.Changed):
            select.set_options(options)
            select.value = current

    def render_status(self) -> None:
        """Reflect the app's current AI state — called on mount and by the app after a
        health check completes."""
        self._refresh_models()
        config: GroveConfig = self.app.config
        if not config.ai_enabled:
            self.set_status("○ Disabled", "dim")
            return
        detail = self.app.ai_health_detail
        if not detail:
            self.set_status("… Checking Ollama", "dim")
        elif self.app.ai_available:
            self.set_status(
                f"● {detail}",
                theme.status_style(self.app.current_theme, "A", theme.GREEN),
            )
        else:
            self.set_status(
                f"● {detail}",
                theme.status_style(self.app.current_theme, "U", theme.RED),
            )

    def set_status(self, text: str, color: str = "") -> None:
        from rich.text import Text

        self.query_one("#ai-status", Static).update(Text(text, style=color) if color else text)
