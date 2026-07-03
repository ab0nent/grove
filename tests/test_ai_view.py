"""AI tab wiring: toggling persists config + drives the health check, and the AI
affordances stay inert while AI is unavailable."""

from textual.widgets import Checkbox

from grove.ai.service import AIHealth, AIService
from grove.app import GroveApp
from grove.config import GroveConfig
from grove.views.changes_view import ChangesView


async def test_enabling_persists_and_runs_health_check(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    async def fake_health(self):
        return AIHealth(True, True, "Connected — ready")

    monkeypatch.setattr(AIService, "health_check", fake_health)

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("4")
        await pilot.pause()
        app.query_one("#ollama-enabled", Checkbox).value = True  # fires Checkbox.Changed
        for _ in range(50):
            if app.ai_available:
                break
            await pilot.pause(0.05)
        assert app.ai_available is True
        assert GroveConfig.load().ai_enabled is True  # persisted to the XDG path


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
