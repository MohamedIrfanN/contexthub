"""Cross-machine sync, local-first: no server, no accounts.

Transport is any synced folder (iCloud, Syncthing, NAS, even a git repo).
Each machine appends its new messages to <hostname>.jsonl in that folder
and imports every other machine's file. Everything is idempotent:

  - export is incremental (a kv table remembers the last exported rowid
    per file) and append-only, so synced-folder conflicts are rare
  - import reuses the store's INSERT OR IGNORE dedup and the
    ingested_files (mtime, size) skip, so re-running costs nothing

Messages are already redacted at ingest, so exports never contain live
secrets. Embeddings and summaries are derived data and intentionally not
synced — the importing machine's hourly refresh regenerates them.
"""

from __future__ import annotations

import gzip
import json
import socket
from pathlib import Path

from contexthub.schema import Message
from contexthub.store import Store

_EXPORT_FIELDS = (
    "id", "provider", "session_id", "project_path", "role",
    "content", "timestamp", "tool_calls", "raw",
)


def _ensure_kv(store: Store) -> None:
    store.db.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _kv_get(store: Store, key: str, default: str) -> str:
    _ensure_kv(store)
    row = store.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def _kv_set(store: Store, key: str, value: str) -> None:
    _ensure_kv(store)
    with store.db:
        store.db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))


def _open(path: Path, mode: str):
    return gzip.open(path, mode + "t") if path.suffix == ".gz" else open(path, mode)


def export_messages(store: Store, out_path: Path, incremental: bool = True) -> int:
    """Append messages newer than the last export to out_path. Returns count."""
    state_key = f"export-rowid:{out_path}"
    since = int(_kv_get(store, state_key, "0")) if incremental else 0
    rows = store.db.execute(
        "SELECT rowid, * FROM messages WHERE rowid > ? AND origin = 'local' ORDER BY rowid",
        (since,),
    ).fetchall()
    if not rows:
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with _open(out_path, "a" if incremental else "w") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in _EXPORT_FIELDS}, ensure_ascii=False) + "\n")
    _kv_set(store, state_key, str(rows[-1]["rowid"]))
    return len(rows)


def import_messages(store: Store, in_path: Path) -> int:
    """Merge a bundle into the store. Idempotent. Returns new-message count."""
    messages = []
    with _open(in_path, "r") as f:
        for line in f:
            try:
                d = json.loads(line)
                messages.append(Message(
                    id=d["id"], provider=d["provider"], session_id=d["session_id"],
                    project_path=d.get("project_path", ""), role=d["role"],
                    content=d["content"], timestamp=d.get("timestamp", ""),
                    tool_calls=json.loads(d["tool_calls"]) if isinstance(d.get("tool_calls"), str)
                    else d.get("tool_calls", []),
                    raw=d.get("raw", ""),
                ))
            except (json.JSONDecodeError, KeyError):
                continue
    return store.insert_messages(messages, origin="import")


def sync_dir(store: Store, directory: Path, machine: str | None = None) -> dict[str, int]:
    """Export my new messages to <machine>.jsonl, import everyone else's."""
    directory.mkdir(parents=True, exist_ok=True)
    machine = machine or socket.gethostname().split(".")[0]
    mine = directory / f"{machine}.jsonl"
    result = {"exported": export_messages(store, mine), "imported": 0}
    for path in sorted(directory.glob("*.jsonl*")):
        if path.name.startswith(machine + "."):
            continue
        if store.file_unchanged(path):
            continue
        result["imported"] += import_messages(store, path)
        store.mark_ingested(path)
    return result
