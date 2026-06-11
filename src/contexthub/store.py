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
import struct
from pathlib import Path

from contexthub.schema import Message, Session

DEFAULT_DB_PATH = Path.home() / ".contexthub" / "contexthub.db"
EMBED_DIM = 384  # must match embed.EMBED_DIM; vec0 tables are fixed-dim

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

CREATE TABLE IF NOT EXISTS summaries (
    session_id    TEXT PRIMARY KEY,
    summary       TEXT NOT NULL,
    message_count INTEGER NOT NULL,
    generator     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    session_id TEXT NOT NULL,
    tag        TEXT NOT NULL,
    PRIMARY KEY (session_id, tag)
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
        # check_same_thread off: access is serialized by design (single async
        # loop in the web UI / MCP server, single flush thread in the watcher)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        self._migrate()
        self.vec_enabled = self._load_vec()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(messages)")}
        if "origin" not in cols:
            # 'local' = ingested from this machine's transcripts, 'import' =
            # merged from another machine; only local messages are exported
            with self.db:
                self.db.execute("ALTER TABLE messages ADD COLUMN origin TEXT NOT NULL DEFAULT 'local'")

    def _load_vec(self) -> bool:
        """Load the sqlite-vec extension; semantic search degrades gracefully
        to unavailable if the extension or wheel is missing."""
        try:
            import sqlite_vec
            self.db.enable_load_extension(True)
            sqlite_vec.load(self.db)
            self.db.enable_load_extension(False)
            self.db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS message_vectors "
                f"USING vec0(message_rowid INTEGER PRIMARY KEY, embedding FLOAT[{EMBED_DIM}])"
            )
            return True
        except (ImportError, sqlite3.OperationalError, AttributeError):
            return False

    def close(self) -> None:
        self.db.close()

    def insert_messages(self, messages: list[Message], origin: str = "local") -> int:
        """Insert, ignoring duplicates. Returns number of new rows."""
        with self.db:
            cur = self.db.executemany(
                f"INSERT OR IGNORE INTO messages ({_MSG_COLS}, origin) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [m.to_row() + (origin,) for m in messages],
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
            "SELECT m.session_id, m.provider, m.project_path, MIN(m.timestamp) AS started_at, "
            "MAX(m.timestamp) AS last_at, COUNT(*) AS n, COALESCE(s.summary, '') AS summary "
            "FROM messages m LEFT JOIN summaries s ON s.session_id = m.session_id "
        )
        params: list[object] = []
        if project_path:
            sql += "WHERE m.project_path = ? "
            params.append(project_path)
        sql += "GROUP BY m.session_id ORDER BY last_at DESC LIMIT ?"
        params.append(limit)
        return [
            Session(
                session_id=r["session_id"],
                provider=r["provider"],
                project_path=r["project_path"],
                started_at=r["started_at"],
                last_at=r["last_at"],
                message_count=r["n"],
                summary=r["summary"],
            )
            for r in self.db.execute(sql, params)
        ]

    def sessions_needing_summary(self) -> list[tuple[str, int]]:
        """(session_id, current_message_count) for sessions that are new or
        have grown since their summary was generated."""
        rows = self.db.execute(
            "SELECT m.session_id, COUNT(*) AS n FROM messages m "
            "LEFT JOIN summaries s ON s.session_id = m.session_id "
            "GROUP BY m.session_id HAVING s.message_count IS NULL OR n > s.message_count"
        )
        return [(r["session_id"], r["n"]) for r in rows]

    def upsert_summary(self, session_id: str, summary: str, message_count: int, generator: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO summaries (session_id, summary, message_count, generator) "
                "VALUES (?,?,?,?)",
                (session_id, summary, message_count, generator),
            )

    def unembedded(self, limit: int = 100_000) -> list[tuple[int, str]]:
        """(rowid, content) of embeddable messages with no vector yet."""
        done = {r[0] for r in self.db.execute("SELECT message_rowid FROM message_vectors")}
        rows = self.db.execute(
            "SELECT rowid, content FROM messages "
            "WHERE role IN ('user','assistant') AND length(content) >= 40"
        )
        return [(r["rowid"], r["content"]) for r in rows if r["rowid"] not in done][:limit]

    def insert_vectors(self, vectors: list[tuple[int, list[float]]]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO message_vectors (message_rowid, embedding) VALUES (?, ?)",
                [(rowid, struct.pack(f"{len(v)}f", *v)) for rowid, v in vectors],
            )

    def semantic_search(
        self,
        query_vector: list[float],
        project_path: str | None = None,
        provider: str | None = None,
        limit: int = 20,
    ) -> list[Message]:
        """KNN over message vectors. Filters apply after the vector match,
        so we over-fetch when filtering."""
        k = limit * 10 if (project_path or provider) else limit
        cols = ", ".join(f"messages.{c}" for c in _MSG_COLS.split(", "))
        rows = self.db.execute(
            f"SELECT {cols} FROM message_vectors "
            "JOIN messages ON messages.rowid = message_vectors.message_rowid "
            "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (struct.pack(f"{len(query_vector)}f", *query_vector), k),
        )
        out = []
        for r in rows:
            if project_path and r["project_path"] != project_path:
                continue
            if provider and r["provider"] != provider:
                continue
            out.append(_row_to_message(r))
            if len(out) >= limit:
                break
        return out

    def add_tag(self, session_id: str, tag: str) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO tags (session_id, tag) VALUES (?,?)",
                            (session_id, tag.strip().lower()))

    def remove_tag(self, session_id: str, tag: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM tags WHERE session_id = ? AND tag = ?",
                            (session_id, tag.strip().lower()))

    def tags_for(self, session_ids: list[str]) -> dict[str, list[str]]:
        if not session_ids:
            return {}
        marks = ",".join("?" * len(session_ids))
        out: dict[str, list[str]] = {}
        for r in self.db.execute(
            f"SELECT session_id, tag FROM tags WHERE session_id IN ({marks}) ORDER BY tag",
            session_ids,
        ):
            out.setdefault(r["session_id"], []).append(r["tag"])
        return out

    def projects(self) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT DISTINCT project_path FROM messages WHERE project_path != '' ORDER BY project_path")]

    def stats(self, days: int = 30) -> dict:
        one = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        per_day = {
            r["d"]: r["n"] for r in self.db.execute(
                "SELECT substr(timestamp, 1, 10) AS d, COUNT(*) AS n FROM messages "
                "WHERE d != '' GROUP BY d ORDER BY d DESC LIMIT ?", (days,))
        }
        providers = {
            r["provider"]: r["n"] for r in self.db.execute(
                "SELECT provider, COUNT(*) AS n FROM messages GROUP BY provider ORDER BY n DESC")
        }
        top_projects = [
            {"project": r["project_path"], "messages": r["n"]} for r in self.db.execute(
                "SELECT project_path, COUNT(*) AS n FROM messages WHERE project_path != '' "
                "GROUP BY project_path ORDER BY n DESC LIMIT 8")
        ]
        return {
            "messages": one("SELECT COUNT(*) FROM messages"),
            "sessions": one("SELECT COUNT(DISTINCT session_id) FROM messages"),
            "projects": one("SELECT COUNT(DISTINCT project_path) FROM messages WHERE project_path != ''"),
            "per_day": per_day,
            "providers": providers,
            "top_projects": top_projects,
        }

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
