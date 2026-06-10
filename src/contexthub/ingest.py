"""Backfill: walk every adapter's watch paths and ingest all matching files.

Files whose (mtime, size) match the ingested_files table are skipped, so
repeated runs only touch what changed. Used by `contexthub ingest` and on
watcher startup.
"""

from __future__ import annotations

from pathlib import Path

from contexthub.adapters import ALL_ADAPTERS
from contexthub.adapters.base import Adapter
from contexthub.redact import redact_message
from contexthub.store import Store


def ingest_file(store: Store, adapter: Adapter, path: Path) -> int:
    """Parse one file, redact secrets, insert. Returns number of new messages."""
    if store.file_unchanged(path):
        return 0
    new = store.insert_messages([redact_message(m) for m in adapter.parse_file(path)])
    store.mark_ingested(path)
    return new


def ingest_all(store: Store, adapters: list[Adapter] = ALL_ADAPTERS) -> dict[str, int]:
    """Backfill every provider. Returns {provider: new_message_count}."""
    counts: dict[str, int] = {}
    for adapter in adapters:
        counts[adapter.name] = 0
        for root in adapter.watch_paths():
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if path.is_file() and adapter.matches(path):
                    counts[adapter.name] += ingest_file(store, adapter, path)
    return counts
