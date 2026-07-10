"""AIService against a mocked Ollama endpoint (no real network)."""

import httpx
import pytest

from grove.ai import AIError, AIService
from grove.ai.service import is_local_url, ollama_url_error
from grove.config import GroveConfig

CONFIG = GroveConfig(ai_enabled=True, ollama_url="http://ollama.test", ollama_model="qwen2.5-coder:3b")


def service(handler) -> AIService:
    return AIService(CONFIG, transport=httpx.MockTransport(handler))


async def test_health_model_present():
    def handler(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:3b"}]})

    health = await service(handler).health_check()
    assert health.reachable and health.model_present


async def test_health_model_absent():
    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})

    health = await service(handler).health_check()
    assert health.reachable and not health.model_present
    assert "not pulled" in health.detail


async def test_health_matches_omitted_latest_tag():
    cfg = GroveConfig(ollama_model="qwen2.5-coder")

    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:latest"}]})

    health = await AIService(cfg, transport=httpx.MockTransport(handler)).health_check()
    assert health.model_present


async def test_health_reports_available_models():
    def handler(request):
        return httpx.Response(
            200, json={"models": [{"name": "qwen2.5-coder:3b"}, {"name": "llama3.2:3b"}]}
        )

    health = await service(handler).health_check()
    assert health.models == ["qwen2.5-coder:3b", "llama3.2:3b"]


async def test_health_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    health = await service(handler).health_check()
    assert not health.reachable and not health.model_present


async def test_health_refuses_non_http_url():
    # diffs are POSTed to this address: a hand-edited config with a non-http
    # scheme must fail the health check (which gates every AI feature)
    cfg = GroveConfig(ai_enabled=True, ollama_url="file:///etc", ollama_model="m")

    def handler(request):  # pragma: no cover - must never be reached
        raise AssertionError("request should not be sent")

    health = await AIService(cfg, transport=httpx.MockTransport(handler)).health_check()
    assert not health.reachable
    assert "http" in health.detail


def test_ollama_url_error_accepts_plain_http():
    assert ollama_url_error("http://localhost:11434") is None
    assert ollama_url_error("https://ollama.lan:11434") is None


def test_ollama_url_error_refuses_other_schemes_and_hostless():
    for url in ("file:///etc/passwd", "ftp://x", "localhost:11434", "http://", "", "http://["):
        assert ollama_url_error(url) is not None


def test_is_local_url_loopback_only():
    for url in ("http://localhost:11434", "http://127.0.0.1", "http://127.1.2.3", "http://[::1]:1"):
        assert is_local_url(url)
    for url in ("http://ollama.lan", "http://192.168.1.5:11434", "http://["):
        assert not is_local_url(url)


async def test_commit_message_strips_code_fence():
    def handler(request):
        assert request.url.path == "/api/generate"
        return httpx.Response(200, json={"response": "```\nAdd login timeout handling\n```"})

    assert await service(handler).generate_commit_message("diff") == "Add login timeout handling"


async def test_summary_strips_quotes():
    def handler(request):
        return httpx.Response(200, json={"response": '"Refactors the parser."'})

    assert await service(handler).summarize_changes("diff") == "Refactors the parser."


async def test_branch_name_kebab_cased():
    def handler(request):
        return httpx.Response(200, json={"response": "Fix Login Timeout!"})

    assert await service(handler).suggest_branch_name("fix the login timeout") == "fix-login-timeout"


async def test_empty_response_raises():
    def handler(request):
        return httpx.Response(200, json={"response": "   "})

    with pytest.raises(AIError):
        await service(handler).generate_commit_message("diff")


async def test_http_error_raises_ai_error():
    def handler(request):
        return httpx.Response(500, text="boom")

    with pytest.raises(AIError):
        await service(handler).summarize_changes("diff")
