"""SQLite store with FTS5 full-text search.

Single-file database at ~/.contexthub/contexthub.db. Messages are inserted
with INSERT OR IGNORE on their stable id, so re-ingesting a file (backfill
after a watch, resumed sessions, format re-parses) never duplicates rows.

The FTS5 index is an external-content table over messages(content), kept
in sync by triggers — search hits join back to the full row.

ingested_files(path, mtime, size) lets backfill skip unchanged files.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from contexthub.schema import Message, Session

DEFAULT_DB_PATH = Path.home() / ".contexthub" / "contexthub.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id           TEXT PRIMARY KEY,
    provider     TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    project_path TEXT NOT NULL,
    role         TEXT NOT NULL,
    content      TEXT NOT NULL,
    timestamp    TEXT NOT NULL,
    tool_calls   TEXT NOT NULL DEFAULT '[]',
    raw          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_messages_project ON messages(project_path, timestamp);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content=messages, content_rowid=rowid
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
END;

CREATE TABLE IF NOT EXISTS ingested_files (
    path  TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    size  INTEGER NOT NULL
);
"""

_MSG_COLS = "id, provider, session_id, project_path, role, content, timestamp, tool_calls, raw"


def _row_to_message(row: sqlite3.Row) -> Message:
    return Message(
        id=row["id"],
        provider=row["provider"],
        session_id=row["session_id"],
        project_path=row["project_path"],
        role=row["role"],
        content=row["content"],
        timestamp=row["timestamp"],
        tool_calls=json.loads(row["tool_calls"] or "[]"),
        raw=row["raw"],
    )


class Store:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    def insert_messages(self, messages: list[Message]) -> int:
        """Insert, ignoring duplicates. Returns number of new rows."""
        with self.db:
            cur = self.db.executemany(
                f"INSERT OR IGNORE INTO messages ({_MSG_COLS}) VALUES (?,?,?,?,?,?,?,?,?)",
                [m.to_row() for m in messages],
            )
            return cur.rowcount

    def search(
        self,
        query: str,
        project_path: str | None = None,
        provider: str | None = None,
        limit: int = 20,
    ) -> list[Message]:
        """FTS5 full-text search, newest first within relevance order."""
        cols = ", ".join(f"messages.{c}" for c in _MSG_COLS.split(", "))
        sql = (
            f"SELECT {cols} FROM messages "
            "JOIN messages_fts ON messages_fts.rowid = messages.rowid "
            "WHERE messages_fts MATCH ?"
        )
        params: list[object] = [query]
        if project_path:
            sql += " AND project_path = ?"
            params.append(project_path)
        if provider:
            sql += " AND provider = ?"
            params.append(provider)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        return [_row_to_message(r) for r in self.db.execute(sql, params)]

    def get_session(self, session_id: str) -> list[Message]:
        rows = self.db.execute(
            f"SELECT {_MSG_COLS} FROM messages WHERE session_id = ? ORDER BY timestamp, id",
            (session_id,),
        )
        return [_row_to_message(r) for r in rows]

    def recent_sessions(self, project_path: str | None = None, limit: int = 10) -> list[Session]:
        sql = (
            "SELECT session_id, provider, project_path, MIN(timestamp) AS started_at, "
            "MAX(timestamp) AS last_at, COUNT(*) AS n FROM messages "
        )
        params: list[object] = []
        if project_path:
            sql += "WHERE project_path = ? "
            params.append(project_path)
        sql += "GROUP BY session_id ORDER BY last_at DESC LIMIT ?"
        params.append(limit)
        return [
            Session(
                session_id=r["session_id"],
                provider=r["provider"],
                project_path=r["project_path"],
                started_at=r["started_at"],
                last_at=r["last_at"],
                message_count=r["n"],
            )
            for r in self.db.execute(sql, params)
        ]

    def file_unchanged(self, path: Path) -> bool:
        try:
            stat = path.stat()
        except OSError:
            return True
        row = self.db.execute(
            "SELECT mtime, size FROM ingested_files WHERE path = ?", (str(path),)
        ).fetchone()
        return row is not None and row["mtime"] == stat.st_mtime and row["size"] == stat.st_size

    def mark_ingested(self, path: Path) -> None:
        try:
            stat = path.stat()
        except OSError:
            return
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO ingested_files (path, mtime, size) VALUES (?,?,?)",
                (str(path), stat.st_mtime, stat.st_size),
            )
