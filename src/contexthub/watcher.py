"""Live ingestion: watchdog observers on every adapter's watch paths.

Agents append many lines per second mid-turn, so filesystem events are
debounced: observer callbacks (which run on watchdog's thread) only add
the path to a dirty set; the main thread flushes it every FLUSH_SECONDS.
This also keeps all SQLite access on one thread.

Re-parsing a touched file is idempotent thanks to the store's
INSERT OR IGNORE — only genuinely new lines become rows.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from contexthub.adapters import ALL_ADAPTERS, adapter_for
from contexthub.ingest import ingest_all, ingest_file
from contexthub.store import Store

FLUSH_SECONDS = 2.0


class _DirtyPaths(FileSystemEventHandler):
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.paths: set[Path] = set()

    def on_created(self, event: FileSystemEvent) -> None:
        self._add(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._add(event)

    def _add(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        path = Path(str(event.src_path))
        if adapter_for(path) is not None:
            with self.lock:
                self.paths.add(path)

    def drain(self) -> set[Path]:
        with self.lock:
            paths, self.paths = self.paths, set()
            return paths


def watch(store: Store) -> None:
    """Backfill, then block forever ingesting changes as they happen."""
    counts = ingest_all(store)
    print(f"backfill: {counts}", flush=True)

    handler = _DirtyPaths()
    observer = Observer()
    watched = 0
    for adapter in ALL_ADAPTERS:
        for root in adapter.watch_paths():
            if root.exists():
                observer.schedule(handler, str(root), recursive=True)
                watched += 1
    observer.start()
    print(f"watching {watched} directories", flush=True)

    try:
        while True:
            time.sleep(FLUSH_SECONDS)
            for path in handler.drain():
                adapter = adapter_for(path)
                if adapter is None:
                    continue
                new = ingest_file(store, adapter, path)
                if new:
                    print(f"+{new} messages from {adapter.name}: {path.name}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
