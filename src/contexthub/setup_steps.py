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
from contexthub.service import (
    AGENTS_DIR, DEPLOY_VENV, EMBED_LABEL, WATCH_LABEL, _domain, _launchctl,
)
from contexthub.service import install as service_install
from contexthub.service import state as service_state
from contexthub.store import Store

CLAUDE_CONFIG = Path.home() / ".claude.json"
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
DATA_DIR = Path.home() / ".contexthub"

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
    newest = store.db.execute("SELECT MAX(timestamp) FROM messages").fetchone()[0] or ""
    return {"ok": n > 0, "messages": n, "newest": newest}


def check_embeddings(store: Store) -> dict:
    if not store.vec_enabled:
        return {"ok": False, "vectors": 0, "pending": 0, "unavailable": True}
    vectors = store.db.execute("SELECT COUNT(*) FROM message_vectors").fetchone()[0]
    pending = len(store.unembedded())
    # a live system always has a few just-ingested stragglers; "enabled"
    # means vectors exist and either nothing is pending or hourly refresh
    # upkeep is configured. Plist presence, not launchd load state: a
    # paused system still counts as maintained (refresh runs at start)
    maintained = (AGENTS_DIR / f"{EMBED_LABEL}.plist").exists()
    return {"ok": vectors > 0 and (pending == 0 or maintained),
            "vectors": vectors, "pending": pending}


def check_services() -> dict:
    states = {"watch": service_state(WATCH_LABEL), "embed": service_state(EMBED_LABEL)}
    # watch is KeepAlive (must be running); embed is an hourly StartInterval
    # job, which launchd reports as "not running" between executions —
    # healthy means installed, not currently executing
    ok = states["watch"] == "running" and states["embed"] != "not installed"
    # plists on disk but job unloaded = paused (bootout); no plists = uninstalled
    installed = all((AGENTS_DIR / f"{label}.plist").exists() for label in (WATCH_LABEL, EMBED_LABEL))
    return {"ok": ok, "states": states, "installed": installed,
            "paused": installed and states["watch"] == "not installed"}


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


def pause_watch() -> None:
    _launchctl("bootout", f"{_domain()}/{WATCH_LABEL}")
    if service_state(WATCH_LABEL) == "running":
        raise RuntimeError("watcher did not stop")


def resume_watch() -> None:
    import time
    plist = AGENTS_DIR / f"{WATCH_LABEL}.plist"
    if not plist.exists():
        raise RuntimeError("services not installed — use Install services instead")
    _launchctl("enable", f"{_domain()}/{WATCH_LABEL}")  # clear any persistent stop
    for _ in range(10):
        if _launchctl("bootstrap", _domain(), str(plist)).returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("watcher did not start")


def uninstall_services() -> None:
    from contexthub.service import uninstall
    uninstall()


def _service_start() -> None:
    from contexthub.service import start
    start()


def _service_stop() -> None:
    from contexthub.service import stop
    stop()


def disconnect_claude() -> None:
    if shutil.which("claude"):
        subprocess.run(["claude", "mcp", "remove", "--scope", "user", "contexthub"],
                       capture_output=True, text=True, timeout=30)
    if not claude_registered():
        return
    _backup(CLAUDE_CONFIG)
    config = json.loads(CLAUDE_CONFIG.read_text())
    config.get("mcpServers", {}).pop("contexthub", None)
    CLAUDE_CONFIG.write_text(json.dumps(config, indent=2))


def disconnect_codex() -> None:
    if shutil.which("codex"):
        subprocess.run(["codex", "mcp", "remove", "contexthub"],
                       capture_output=True, text=True, timeout=30)
    if not codex_registered():
        return
    _backup(CODEX_CONFIG)
    out, skipping = [], False
    for line in CODEX_CONFIG.read_text().splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = stripped == "[mcp_servers.contexthub]" or \
                stripped.startswith("[mcp_servers.contexthub.")
        if not skipping:
            out.append(line)
    CODEX_CONFIG.write_text("".join(out))
    if codex_registered():
        raise RuntimeError("could not remove contexthub from codex config")


def delete_data() -> None:
    """Full teardown: disconnect agents, remove services, wipe ~/.contexthub
    (database, vectors, logs, deployed venv). Source transcripts in
    ~/.claude and ~/.codex are never touched."""
    disconnect_claude()
    disconnect_codex()
    uninstall_services()
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR, ignore_errors=True)


def status(store: Store, light: bool = False) -> dict:
    """Full status drives the wizard. light=True skips the expensive checks
    (provider file scans, unembedded count) — enough for the dashboard's
    system bar, cheap enough to poll."""
    with _lock:
        tasks = {k: dict(v) for k, v in _tasks.items()}
    out = {
        "history": check_history(store),
        "services": check_services(),
        "mcp": check_mcp(),
        "tasks": tasks,
    }
    if not light:
        out["providers"] = check_providers()
        out["embeddings"] = check_embeddings(store)
    return out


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


def run_step(step: str, payload: dict | None = None) -> bool:
    """Kick off a step's action in the background. Returns False on unknown
    step (or unconfirmed delete). Each action uses its own Store (own
    SQLite connection)."""
    if step == "delete-data" and (payload or {}).get("confirm") != "delete":
        return False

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
        "pause-watch": pause_watch,
        "resume-watch": resume_watch,
        "start-services": _service_start,
        "stop-services": _service_stop,
        "uninstall-services": uninstall_services,
        "disconnect-claude": disconnect_claude,
        "disconnect-codex": disconnect_codex,
        "delete-data": delete_data,
    }
    if step not in actions:
        return False
    _run_in_thread(step, actions[step])
    return True
