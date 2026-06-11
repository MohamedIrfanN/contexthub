from contexthub.cli import format_status


def fake_status(watch="running", embed="not running", installed=True, paused=False,
                claude=True, codex=False):
    return {
        "services": {"states": {"watch": watch, "embed": embed},
                     "installed": installed, "paused": paused, "ok": True},
        "history": {"ok": True, "messages": 73361},
        "embeddings": {"ok": True, "vectors": 16140, "pending": 3},
        "mcp": {"ok": False, "claude": claude, "codex": codex, "command": "x serve"},
    }


def test_format_status_running():
    out = format_status(fake_status(), "2026-06-11T08:34:50.357Z")
    assert "watcher running · refresh scheduled (hourly)" in out
    assert "73,361 messages" in out
    assert "16,140 vectors · 3 pending" in out
    assert "claude-code ✓ · codex ✗" in out


def test_format_status_paused_and_uninstalled():
    out = format_status(fake_status(watch="not installed", embed="not installed", paused=True), "")
    assert "watcher paused · refresh paused" in out
    out = format_status(fake_status(installed=False), "")
    assert "watcher not installed · refresh not installed" in out
    assert "newest unknown" in out
