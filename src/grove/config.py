"""Persisted user settings for Grove.

The settings today are the AI (Ollama) integration and the Explorer tree's icon
style. This is a pure module — no Textual imports — so it can be loaded before
the app starts and unit-tested in isolation. Settings live in a small JSON file
under the XDG config directory.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "gemma4"
DEFAULT_THEME = "Material"


def config_path() -> Path:
    """Location of the config file: ``$XDG_CONFIG_HOME/grove/config.json`` (falling
    back to ``~/.config/grove/config.json`` when the env var is unset)."""
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "grove" / "config.json"


@dataclass
class GroveConfig:
    ai_enabled: bool = False
    ollama_url: str = DEFAULT_OLLAMA_URL
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    theme: str = DEFAULT_THEME
    # Explorer tree icons: Nerd Font glyphs with per-type colors instead of the
    # default emoji. Off by default because the glyphs only render when the
    # terminal uses a Nerd Font-patched font. No UI toggle — set it in the
    # config file; it is read at startup.
    nerd_font_icons: bool = False
    # Opt-in staging mode (Step 12): Local Changes splits into Staged /
    # Unstaged / Untracked sections and the user manipulates the real index
    # (stage/unstage files and hunks, commit exactly the staged set) instead of
    # the classic mark-based commit. Off by default — the classic mode is
    # unchanged. No UI toggle yet; set it in the config file, read at startup.
    staging_mode: bool = False
    # Periodic background `git fetch --prune` so the ↓behind badge tracks the
    # remote without a manual fetch. This is the interval in seconds; 0 disables
    # it. It runs the same sanctioned `fetch_prune` mutation as the manual `f`
    # key, but on a timer with no per-fetch confirmation — safe because fetch
    # only ever touches remote-tracking refs (never the working tree, index, or
    # local branches). No UI toggle; set it in the config file, read at startup.
    auto_fetch_interval: int = 300

    @classmethod
    def load(cls) -> GroveConfig:
        """Read the config file, tolerating a missing file or malformed JSON by
        returning defaults. Unknown keys are ignored so older/newer files still load."""
        try:
            raw = json.loads(config_path().read_text())
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n")
