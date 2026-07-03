"""AI assist layer for Grove.

Pure — no Textual imports — mirroring the ``git/`` layer's boundary. Wraps a local
Ollama endpoint over HTTP and turns diffs/intents into short text (commit messages,
summaries, branch names). It only ever *reads* git output and *drafts* text; it never
mutates the repository.
"""

from grove.ai.service import AIError, AIHealth, AIService

__all__ = ["AIError", "AIHealth", "AIService"]
