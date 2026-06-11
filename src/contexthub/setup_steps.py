"""Setup wizard backend: every step is a check (read local state) plus an
action (the same functions the CLI calls). The web UI polls status() and
fires run_step(); checks re-verify after every action, so a step only
turns green when reality says so — even if the user did it via terminal.

MCP registration prefers each tool's own CLI (`claude mcp add` /
`codex mcp add`); the fallback is a conservative config merge that adds
only the contexthub entry, after writing a timestamped backup. We never
regenerate another tool's config file.
"""

from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from contexthub.adapters import ALL_ADAPTERS
from contexthub.service import DEPLOY_VENV, EMBED_LABEL, WATCH_LABEL
from contexthub.service import install as service_install
from contexthub.service import state as service_state
from contexthub.store import Store

CLAUDE_CONFIG = Path.home() / ".claude.json"
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"

_tasks: dict[str, dict] = {}
_lock = threading.Lock()


def serve_command() -> list[str]:
    """Command agents should run for the MCP server. Prefers the deployed
    venv (stable path, survives moves of the dev checkout)."""
    deployed = DEPLOY_VENV / "bin" / "contexthub"
    if deployed.exists():
        return [str(deployed), "serve"]
    return [str(Path(sys.executable).parent / "contexthub"), "serve"]


def _backup(path: Path) -> None:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, path.with_name(path.name + f".{stamp}.contexthub-backup"))


def check_providers() -> dict:
    found = {}
    for adapter in ALL_ADAPTERS:
        n = 0
        for root in adapter.watch_paths():
            if root.exists():
                n += sum(1 for p in root.rglob("*") if p.is_file() and adapter.matches(p))
        found[adapter.name] = n
    return {"ok": any(found.values()), "found": found}


def check_history(store: Store) -> dict:
    n = store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    return {"ok": n > 0, "messages": n}


def check_embeddings(store: Store) -> dict:
    if not store.vec_enabled:
        return {"ok": False, "vectors": 0, "pending": 0, "unavailable": True}
    vectors = store.db.execute("SELECT COUNT(*) FROM message_vectors").fetchone()[0]
    pending = len(store.unembedded())
    # a live system always has a few just-ingested stragglers; "enabled"
    # means vectors exist and either nothing is pending or the hourly
    # refresh service is installed to absorb the trickle
    maintained = service_state(EMBED_LABEL) != "not installed"
    return {"ok": vectors > 0 and (pending == 0 or maintained),
            "vectors": vectors, "pending": pending}


def check_services() -> dict:
    states = {"watch": service_state(WATCH_LABEL), "embed": service_state(EMBED_LABEL)}
    # watch is KeepAlive (must be running); embed is an hourly StartInterval
    # job, which launchd reports as "not running" between executions —
    # healthy means installed, not currently executing
    ok = states["watch"] == "running" and states["embed"] != "not installed"
    return {"ok": ok, "states": states}


def claude_registered() -> bool:
    try:
        config = json.loads(CLAUDE_CONFIG.read_text())
        return "contexthub" in config.get("mcpServers", {})
    except (OSError, json.JSONDecodeError):
        return False


def codex_registered() -> bool:
    try:
        import tomllib
        config = tomllib.loads(CODEX_CONFIG.read_text())
        return "contexthub" in config.get("mcp_servers", {})
    except (OSError, Exception):
        return False


def check_mcp() -> dict:
    claude, codex = claude_registered(), codex_registered()
    return {"ok": claude and codex, "claude": claude, "codex": codex,
            "command": " ".join(serve_command())}


def register_claude() -> None:
    command = serve_command()
    if shutil.which("claude"):
        subprocess.run(["claude", "mcp", "add", "--scope", "user", "contexthub", "--", *command],
                       capture_output=True, text=True, timeout=30)
    if claude_registered():
        return
    config = json.loads(CLAUDE_CONFIG.read_text()) if CLAUDE_CONFIG.exists() else {}
    if CLAUDE_CONFIG.exists():
        _backup(CLAUDE_CONFIG)
    config.setdefault("mcpServers", {})["contexthub"] = {
        "type": "stdio", "command": command[0], "args": command[1:],
    }
    CLAUDE_CONFIG.write_text(json.dumps(config, indent=2))


def register_codex() -> None:
    command = serve_command()
    if shutil.which("codex"):
        subprocess.run(["codex", "mcp", "add", "contexthub", "--", *command],
                       capture_output=True, text=True, timeout=30)
    if codex_registered():
        return
    CODEX_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    if CODEX_CONFIG.exists():
        _backup(CODEX_CONFIG)
    args = ", ".join(f'"{a}"' for a in command[1:])
    block = f'\n[mcp_servers.contexthub]\ncommand = "{command[0]}"\nargs = [{args}]\n'
    with open(CODEX_CONFIG, "a") as f:
        f.write(block)


def status(store: Store) -> dict:
    with _lock:
        tasks = {k: dict(v) for k, v in _tasks.items()}
    return {
        "providers": check_providers(),
        "history": check_history(store),
        "embeddings": check_embeddings(store),
        "services": check_services(),
        "mcp": check_mcp(),
        "tasks": tasks,
    }


def _run_in_thread(step: str, target) -> None:
    with _lock:
        if _tasks.get(step, {}).get("running"):
            return
        _tasks[step] = {"running": True, "error": "", "progress": 0, "total": 0}

    def wrapper():
        try:
            target()
            with _lock:
                _tasks[step]["running"] = False
        except Exception as e:  # surfaced to the UI, never crashes the server
            with _lock:
                _tasks[step].update(running=False, error=str(e))

    threading.Thread(target=wrapper, daemon=True).start()


def run_step(step: str) -> bool:
    """Kick off a step's action in the background. Returns False on unknown
    step. Each action uses its own Store (own SQLite connection)."""

    def ingest_action():
        from contexthub.ingest import ingest_all
        ingest_all(Store())

    def embed_action():
        from contexthub.embed import embed_pending

        def on_progress(done: int, total: int) -> None:
            with _lock:
                _tasks["embed"].update(progress=done, total=total)
        embed_pending(Store(), on_progress=on_progress)

    def services_action():
        service_install()

    actions = {
        "ingest": ingest_action,
        "embed": embed_action,
        "services": services_action,
        "mcp-claude": register_claude,
        "mcp-codex": register_codex,
    }
    if step not in actions:
        return False
    _run_in_thread(step, actions[step])
    return True
