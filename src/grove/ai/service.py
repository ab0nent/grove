"""Async client for a local Ollama endpoint, plus the task-specific prompts Grove uses.

Pure module (no Textual imports). All network work goes through httpx. A fresh
``AsyncClient`` is created per request — calls are infrequent, and this keeps the
service free of lifecycle/close plumbing so the app can rebuild it on a config change
by simply constructing a new instance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from grove.config import GroveConfig

# Keep small local models on task — a few thousand lines of diff is plenty of signal
# and avoids blowing the context window of a 1.5B/3B model.
MAX_DIFF_CHARS = 12000

_HEALTH_TIMEOUT = httpx.Timeout(5.0)
_GENERATE_TIMEOUT = httpx.Timeout(60.0)


class AIError(Exception):
    """Raised when a generation request fails (network error, bad status, empty reply)."""


def ollama_url_error(url: str) -> str | None:
    """Why *url* can't be used as the Ollama endpoint, or ``None`` when it can.

    Diffs are posted to this address, so only plain ``http``/``https`` URLs
    with a host are accepted — no other schemes, whatever httpx might make of
    them. Checked both when the AI tab applies a URL and by ``health_check``,
    so a hand-edited config file gets the same refusal.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "the Ollama address is not a valid URL"
    if parts.scheme not in ("http", "https") or not host:
        return "the Ollama address must be a full http:// or https:// URL"
    return None


def is_local_url(url: str) -> bool:
    """True when *url* points at this machine (loopback) — used to warn that
    diffs are about to leave it, never to block."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "::1") or host.startswith("127.")


@dataclass
class AIHealth:
    reachable: bool
    model_present: bool
    detail: str
    models: list[str] = field(default_factory=list)
    """Model names the server reported via ``/api/tags`` — feeds the AI tab's
    model dropdown, so the user picks from what is actually pulled."""


_COMMIT_PROMPT = """\
You are writing a git commit message for the staged changes shown as a diff below.
Write it in imperative mood. The first line is a concise summary of at most 72
characters. If the change warrants it, add a blank line and a short body of one or two
sentences. Output only the commit message — no code fences, no preamble, no quotes.

Diff:
{diff}
"""

_COMMIT_SUMMARY_PROMPT = """\
Summarize what the following git commit does, in one or two plain sentences, for a
developer skimming history. Do not restate the diff line by line. Output only the
summary — no preamble, no code fences.

Subject: {subject}

Diff:
{diff}
"""

_CHANGES_SUMMARY_PROMPT = """\
Summarize the uncommitted working-tree changes below in a single short sentence, so a
developer knows at a glance what is in progress. Output only the sentence.

Diff:
{diff}
"""

_BRANCH_PROMPT = """\
Suggest one short git branch name for the described work. Use lowercase kebab-case
(ascii letters, digits, and hyphens only), no spaces, at most 40 characters. Output
only the branch name.

Work: {intent}
"""


class AIService:
    def __init__(self, config: GroveConfig, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = config.ollama_url.rstrip("/")
        self.model = config.ollama_model
        # injected only by tests (httpx.MockTransport); None → real network
        self._transport = transport

    # ---- health -----------------------------------------------------------------

    async def health_check(self) -> AIHealth:
        """Probe ``/api/tags``. Never raises — a failure becomes ``reachable=False`` so
        the UI can render a status line rather than crash."""
        error = ollama_url_error(self.base_url)
        if error is not None:
            return AIHealth(False, False, error.capitalize())
        try:
            async with self._client(_HEALTH_TIMEOUT) as client:
                response = await client.get("/api/tags")
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError):
            return AIHealth(False, False, "Ollama not reachable at this address")
        names = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        if self._model_in(names):
            return AIHealth(True, True, f"Connected — {self.model} ready", names)
        return AIHealth(True, False, f"Connected, but model '{self.model}' is not pulled", names)

    def _model_in(self, names: list[str]) -> bool:
        """Match the configured model against Ollama's tag list, tolerating an omitted
        ``:tag`` (Ollama stores those as ``:latest``)."""
        for name in names:
            if name == self.model:
                return True
            if ":" not in self.model and name == f"{self.model}:latest":
                return True
        return False

    # ---- generation --------------------------------------------------------------

    async def generate_commit_message(self, diff: str) -> str:
        return _clean(await self._generate(_COMMIT_PROMPT.format(diff=_truncate(diff))))

    async def summarize_commit(self, subject: str, diff: str) -> str:
        prompt = _COMMIT_SUMMARY_PROMPT.format(subject=subject, diff=_truncate(diff))
        return _clean(await self._generate(prompt))

    async def summarize_changes(self, diff: str) -> str:
        return _clean(await self._generate(_CHANGES_SUMMARY_PROMPT.format(diff=_truncate(diff))))

    async def suggest_branch_name(self, intent: str) -> str:
        raw = await self._generate(_BRANCH_PROMPT.format(intent=intent.strip() or "current work"))
        return _kebab(_clean(raw))

    async def _generate(self, prompt: str) -> str:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        try:
            async with self._client(_GENERATE_TIMEOUT) as client:
                response = await client.post("/api/generate", json=payload)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise AIError(str(error)) from error
        text = (data.get("response") or "").strip()
        if not text:
            raise AIError("model returned an empty response")
        return text

    def _client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=self._transport)


def _truncate(diff: str, limit: int = MAX_DIFF_CHARS) -> str:
    if len(diff) <= limit:
        return diff
    return diff[:limit] + "\n… (diff truncated)"


def _clean(text: str) -> str:
    """Strip a wrapping ```code fence``` and surrounding quotes that small models add."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        # drop the opening fence (possibly ```lang) and a trailing fence if present
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        text = text[1:-1].strip()
    return text


def _kebab(text: str) -> str:
    """First line → lowercase ascii kebab-case, suitable as a branch name."""
    first = text.splitlines()[0] if text.splitlines() else ""
    first = first.lower()
    first = re.sub(r"[^a-z0-9]+", "-", first).strip("-")
    return first[:40].strip("-")
