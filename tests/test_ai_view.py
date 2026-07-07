"""AI tab wiring: toggling persists config + drives the health check, the model
dropdown tracks the server's pulled models, Save applies the form, the docs links
open a browser, and the AI affordances stay inert while AI is unavailable."""

from dataclasses import replace

from textual.widgets import Button, Checkbox, Input, Select

from grove.ai.service import AIHealth, AIService
from grove.app import GroveApp
from grove.config import GroveConfig
from grove.views.ai_view import AIView
from grove.views.changes_view import ChangesView


async def test_enabling_persists_and_runs_health_check(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    async def fake_health(self):
        return AIHealth(True, True, "Connected — ready")

    monkeypatch.setattr(AIService, "health_check", fake_health)

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        app.query_one("#ollama-enabled", Checkbox).value = True  # fires Checkbox.Changed
        for _ in range(50):
            if app.ai_available:
                break
            await pilot.pause(0.05)
        assert app.ai_available is True
        assert GroveConfig.load().ai_enabled is True  # persisted to the XDG path


async def test_model_dropdown_lists_server_models_and_applies_pick(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    GroveConfig(ai_enabled=True, ollama_model="qwen2.5-coder:3b").save()

    async def fake_health(self):
        return AIHealth(True, True, "Connected", ["qwen2.5-coder:3b", "llama3.2:3b"])

    monkeypatch.setattr(AIService, "health_check", fake_health)

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        for _ in range(50):
            if app.ai_models:
                break
            await pilot.pause(0.05)
        await pilot.pause()
        options, current = app.query_one(AIView)._model_options()
        assert [value for _, value in options] == ["qwen2.5-coder:3b", "llama3.2:3b"]
        select = app.query_one("#ollama-model", Select)
        assert select.value == "qwen2.5-coder:3b"

        select.value = "llama3.2:3b"  # fires Select.Changed like a user pick
        await pilot.pause()
        assert GroveConfig.load().ollama_model == "llama3.2:3b"  # persisted


async def test_unpulled_model_stays_selectable(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    GroveConfig(ai_enabled=True, ollama_model="gemma4:latest").save()

    async def fake_health(self):
        return AIHealth(True, False, "Connected, but model 'gemma4:latest' is not pulled",
                        ["llama3.2:3b"])

    monkeypatch.setattr(AIService, "health_check", fake_health)

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        for _ in range(50):
            if app.ai_models:
                break
            await pilot.pause(0.05)
        await pilot.pause()
        options, current = app.query_one(AIView)._model_options()
        assert current == "gemma4:latest"
        assert options[0] == ("gemma4:latest — not pulled", "gemma4:latest")
        assert app.query_one("#ollama-model", Select).value == "gemma4:latest"
        assert GroveConfig.load().ollama_model == "gemma4:latest"  # repopulation didn't re-apply


async def test_apply_button_applies_like_submit(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        app.query_one("#ollama-url", Input).value = "http://127.0.0.1:11434"
        app.query_one("#ai-apply", Button).press()
        await pilot.pause()
        assert GroveConfig.load().ollama_url == "http://127.0.0.1:11434"  # persisted


async def test_apply_preserves_non_ai_settings(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    GroveConfig(nerd_font_icons=True).save()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        app.query_one("#ai-apply", Button).press()
        await pilot.pause()
        # the AI form only owns the AI fields — applying it must not reset others
        assert GroveConfig.load().nerd_font_icons is True


async def test_apply_ai_config_preserves_selected_theme(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("ctrl+shift+l")
        await pilot.press("ctrl+shift+l")
        await pilot.pause()
        assert app.theme == "grove-zinc-light"

        stale_config = replace(app.config, theme="grove-zinc-dark", ollama_url="http://127.0.0.1")
        app.apply_ai_config(stale_config)
        await pilot.pause()

        assert GroveConfig.load().theme == "grove-zinc-light"


async def test_docs_links_open_browser(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    opened: list[str] = []
    app = GroveApp(repo)
    monkeypatch.setattr(app, "open_url", lambda url, **kwargs: opened.append(url))
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        # real clicks, not direct action calls: the @click actions must resolve on
        # the docs widget itself. "New to Ollama? " is 15 chars, then the links.
        await pilot.click("#ai-docs", offset=(16, 0))  # inside "Install Ollama"
        await pilot.click("#ai-docs", offset=(35, 0))  # inside "Download and run a model"
        await pilot.pause()
        assert opened == ["https://ollama.com/download", "https://docs.ollama.com/quickstart"]


async def test_features_inert_when_ai_unavailable(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause()
        assert app.ai_available is False  # disabled by default

        called = False

        async def boom(diff):
            nonlocal called
            called = True
            return "nope"

        monkeypatch.setattr(app.ai, "summarize_changes", boom)
        app.query_one(ChangesView).action_summarize()
        await pilot.pause(0.1)
        assert called is False  # gated out before any AI call
