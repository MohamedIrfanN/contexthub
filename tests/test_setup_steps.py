import json

import pytest

from contexthub import setup_steps
from contexthub.schema import Message
from contexthub.store import Store


@pytest.fixture
def configs(tmp_path, monkeypatch):
    claude = tmp_path / ".claude.json"
    codex = tmp_path / "codex" / "config.toml"
    monkeypatch.setattr(setup_steps, "CLAUDE_CONFIG", claude)
    monkeypatch.setattr(setup_steps, "CODEX_CONFIG", codex)
    monkeypatch.setattr(setup_steps.shutil, "which", lambda _: None)  # force file-merge path
    return claude, codex


def test_register_claude_preserves_existing_config(configs):
    claude, _ = configs
    claude.write_text(json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "x"}}}))
    setup_steps.register_claude()
    config = json.loads(claude.read_text())
    assert "contexthub" in config["mcpServers"]
    assert config["mcpServers"]["other"] == {"command": "x"}
    assert config["theme"] == "dark"
    assert setup_steps.claude_registered()
    backups = list(claude.parent.glob("*.contexthub-backup"))
    assert len(backups) == 1


def test_register_claude_fresh_file(configs):
    setup_steps.register_claude()
    assert setup_steps.claude_registered()
    args = json.loads(configs[0].read_text())["mcpServers"]["contexthub"]
    assert args["args"] == ["serve"]


def test_register_codex_appends_block(configs):
    _, codex = configs
    codex.parent.mkdir(parents=True)
    codex.write_text('model = "gpt-5-codex"\n')
    setup_steps.register_codex()
    assert setup_steps.codex_registered()
    text = codex.read_text()
    assert text.startswith('model = "gpt-5-codex"')
    assert "[mcp_servers.contexthub]" in text
    import tomllib
    parsed = tomllib.loads(text)
    assert parsed["model"] == "gpt-5-codex"
    assert parsed["mcp_servers"]["contexthub"]["args"] == ["serve"]


def test_register_is_idempotent(configs):
    setup_steps.register_claude()
    setup_steps.register_claude()
    config = json.loads(configs[0].read_text())
    assert list(config["mcpServers"]) == ["contexthub"]


def test_status_shape_and_run_step(tmp_path, configs, monkeypatch):
    store = Store(tmp_path / "s.db")
    store.insert_messages([Message(id="m1", provider="claude-code", session_id="s",
                                   project_path="/r", role="user", content="hello there friend",
                                   timestamp="2026-06-11T10:00:00Z")])
    s = setup_steps.status(store)
    assert set(s) == {"providers", "history", "embeddings", "services", "mcp", "tasks"}
    assert s["history"] == {"ok": True, "messages": 1}
    assert s["mcp"]["claude"] is False
    assert setup_steps.run_step("nonsense") is False
