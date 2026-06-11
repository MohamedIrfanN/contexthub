"""macOS launchd integration: run contexthub as background services.

`contexthub service install` writes two LaunchAgents and starts them:
  - com.contexthub.watch  — the live watcher, kept alive, starts at login
  - com.contexthub.embed  — embeds new messages hourly (separate process,
    so the embedding model's RAM is only held during the pass)

Plists call the venv's own console script directly (no PATH assumptions —
launchd's environment is minimal). Logs land in ~/.contexthub/logs/.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
LOG_DIR = Path.home() / ".contexthub" / "logs"
DEPLOY_VENV = Path.home() / ".contexthub" / "venv"
WATCH_LABEL = "com.contexthub.watch"
EMBED_LABEL = "com.contexthub.embed"
EMBED_INTERVAL_SECONDS = 3600


def _deploy() -> str:
    """Install contexthub into ~/.contexthub/venv and return its bin path.

    launchd agents cannot read TCC-protected folders like ~/Documents, where
    the dev checkout (and its venv) may live — so services run a dedicated
    copy outside them. Re-run `service install` after code changes.
    """
    project_root = Path(__file__).resolve().parents[2]
    if not (project_root / "pyproject.toml").exists():
        raise SystemExit(f"cannot locate project root from {project_root}")
    if not DEPLOY_VENV.exists():
        subprocess.run([sys.executable, "-m", "venv", str(DEPLOY_VENV)], check=True)
    print(f"deploying into {DEPLOY_VENV} ...")
    subprocess.run(
        [str(DEPLOY_VENV / "bin" / "pip"), "install", "--quiet", "--upgrade", str(project_root)],
        check=True,
    )
    return str(DEPLOY_VENV / "bin" / "contexthub")


def build_plists(bin_path: str, log_dir: Path) -> dict[str, dict]:
    """Pure plist construction, separated for testability."""
    def base(label: str, command: str) -> dict:
        return {
            "Label": label,
            "ProgramArguments": [bin_path, command],
            "RunAtLoad": True,
            "StandardOutPath": str(log_dir / f"{command}.log"),
            "StandardErrorPath": str(log_dir / f"{command}.log"),
        }

    watch = base(WATCH_LABEL, "watch")
    watch["KeepAlive"] = True
    embed = base(EMBED_LABEL, "refresh")
    embed["StartInterval"] = EMBED_INTERVAL_SECONDS
    return {WATCH_LABEL: watch, EMBED_LABEL: embed}


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _bootstrap_with_retry(label: str, path: Path) -> bool:
    # bootout of a running (KeepAlive) job is async; bootstrap fails
    # until the old instance is fully gone
    for _ in range(10):
        result = _launchctl("bootstrap", _domain(), str(path))
        if result.returncode == 0:
            return True
        time.sleep(0.5)
    print(f"FAILED to start {label}: {result.stderr.strip()}")
    return False


def install() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    bin_path = _deploy()
    for label, plist in build_plists(bin_path, LOG_DIR).items():
        path = AGENTS_DIR / f"{label}.plist"
        _launchctl("bootout", f"{_domain()}/{label}")  # ignore failure: not loaded yet
        _launchctl("enable", f"{_domain()}/{label}")   # clear any persistent stop
        path.write_bytes(plistlib.dumps(plist))
        if _bootstrap_with_retry(label, path):
            print(f"installed + started {label}")
    print(f"logs: {LOG_DIR}")


def start() -> None:
    """Make the system live: enable + bootstrap both services from their
    plists, or do a full install if they were never installed. Clears the
    persistent disable flag a previous stop may have set."""
    plists = {label: AGENTS_DIR / f"{label}.plist" for label in (WATCH_LABEL, EMBED_LABEL)}
    if not all(p.exists() for p in plists.values()):
        install()
        return
    for label, path in plists.items():
        _launchctl("enable", f"{_domain()}/{label}")
        if state(label) == "running":
            print(f"{label}: already running")
        elif _bootstrap_with_retry(label, path):
            print(f"started {label}")


def stop() -> None:
    """Stop the system until explicitly started again. launchd's disable
    flag persists across logins and reboots, so stopped means stopped —
    `contexthub start` (or the UI button) is the only way back."""
    for label in (WATCH_LABEL, EMBED_LABEL):
        _launchctl("bootout", f"{_domain()}/{label}")
        _launchctl("disable", f"{_domain()}/{label}")
        print(f"stopped {label}")
    print("stopped until `contexthub start` — survives reboots")


def uninstall() -> None:
    for label in (WATCH_LABEL, EMBED_LABEL):
        _launchctl("bootout", f"{_domain()}/{label}")
        path = AGENTS_DIR / f"{label}.plist"
        if path.exists():
            path.unlink()
        print(f"removed {label}")


def state(label: str) -> str:
    """One of: 'running', 'not installed', or launchd's reported state."""
    result = _launchctl("print", f"{_domain()}/{label}")
    if result.returncode != 0:
        return "not installed"
    line = next((l.strip() for l in result.stdout.splitlines() if "state =" in l), "")
    return line.removeprefix("state = ") or "unknown"


def status() -> None:
    for label in (WATCH_LABEL, EMBED_LABEL):
        print(f"{label}: state = {state(label)}")
