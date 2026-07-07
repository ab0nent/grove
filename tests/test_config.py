"""Config persistence round-trips and tolerates missing / malformed files."""

from grove.config import (
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_THEME,
    GroveConfig,
    config_path,
)


def test_defaults_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = GroveConfig.load()
    assert config.ai_enabled is False
    assert config.ollama_url == DEFAULT_OLLAMA_URL
    assert config.ollama_model == DEFAULT_OLLAMA_MODEL
    assert config.theme == DEFAULT_THEME
    assert config.nerd_font_icons is False
    # auto-fetch is on by default at 5 minutes
    assert config.auto_fetch_interval == 300


def test_save_load_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    GroveConfig(
        ai_enabled=True,
        ollama_url="http://host:1234",
        ollama_model="llama3.2:3b",
        theme="grove-zinc-light",
        nerd_font_icons=True,
        auto_fetch_interval=0,
    ).save()
    assert config_path() == tmp_path / "grove" / "config.json"
    loaded = GroveConfig.load()
    assert loaded.ai_enabled is True
    assert loaded.ollama_url == "http://host:1234"
    assert loaded.ollama_model == "llama3.2:3b"
    assert loaded.theme == "grove-zinc-light"
    assert loaded.nerd_font_icons is True
    assert loaded.auto_fetch_interval == 0


def test_bad_json_falls_back_to_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not valid json")
    assert GroveConfig.load() == GroveConfig()


def test_unknown_keys_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"ai_enabled": true, "future_key": 42}')
    loaded = GroveConfig.load()
    assert loaded.ai_enabled is True
    assert not hasattr(loaded, "future_key")
