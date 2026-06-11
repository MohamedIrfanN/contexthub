"""MCP server exposing the shared context store to any agent.

Runs over stdio so it can be registered in Claude Code, Codex CLI, Cursor,
etc. Read-only: ingestion is the watcher's job (`contexthub watch`).

Register in Claude Code:
    claude mcp add contexthub -- uv run --directory <this repo> contexthub serve
Register in Codex CLI (~/.codex/config.toml):
    [mcp_servers.contexthub]
    command = "uv"
    args = ["run", "--directory", "<this repo>", "contexthub", "serve"]
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from contexthub.schema import Message
from contexthub.store import Store

SNIPPET_CHARS = 500

mcp = FastMCP("contexthub")
_store: Store | None = None
_embedder = None


def _get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def _get_embedder():
    global _embedder
    if _embedder is None:
        from contexthub.embed import Embedder
        _embedder = Embedder()
    return _embedder


def _fmt(m: Message, full: bool = False) -> dict:
    content = m.content if full else m.content[:SNIPPET_CHARS]
    out = {
        "provider": m.provider,
        "session_id": m.session_id,
        "project_path": m.project_path,
        "role": m.role,
        "timestamp": m.timestamp,
        "content": content,
    }
    if m.tool_calls:
        out["tool_calls"] = [{"name": t["name"]} for t in m.tool_calls]
    return out


@mcp.tool()
def search_context(query: str, project_path: str = "", provider: str = "", limit: int = 20) -> list[dict]:
    """Full-text search across chat history from ALL AI coding agents
    (Claude Code, Codex, ...). Use this to recall past work: decisions made,
    bugs fixed, commands run — including by other agents in other tools.

    query: FTS5 syntax — plain words, "exact phrase", AND/OR/NOT.
    project_path: optional absolute repo path to filter to one project.
    provider: optional, one of "claude-code", "codex", "gemini".
    """
    results = _get_store().search(query, project_path or None, provider or None, min(limit, 100))
    return [_fmt(m) for m in results]


@mcp.tool()
def semantic_search(query: str, project_path: str = "", provider: str = "", limit: int = 10) -> list[dict]:
    """Search chat history from ALL AI coding agents by MEANING, not keywords.
    Use when you don't know the exact words — e.g. "that session where we
    debugged the login token problem" finds auth-header discussions too.
    For exact strings (error messages, function names), prefer search_context.

    project_path: optional absolute repo path to filter to one project.
    provider: optional, one of "claude-code", "codex", "gemini".
    """
    store = _get_store()
    if not store.vec_enabled:
        return [{"error": "semantic search unavailable: sqlite-vec not loaded"}]
    query_vector = _get_embedder().embed_query(query)
    results = store.semantic_search(query_vector, project_path or None, provider or None, min(limit, 50))
    return [_fmt(m) for m in results]


@mcp.tool()
def get_session(session_id: str, limit: int = 200) -> list[dict]:
    """Fetch one full conversation transcript by session_id (as returned by
    search_context or recent_activity), oldest message first."""
    messages = _get_store().get_session(session_id)
    return [_fmt(m, full=True) for m in messages[:limit]]


@mcp.tool()
def recent_activity(project_path: str = "", limit: int = 10) -> list[dict]:
    """List recent sessions across all AI coding agents, newest first.
    Use this to see what other agents (or past sessions) recently did,
    optionally filtered to one project by absolute path."""
    sessions = _get_store().recent_sessions(project_path or None, limit)
    return [
        {
            "session_id": s.session_id,
            "provider": s.provider,
            "project_path": s.project_path,
            "started_at": s.started_at,
            "last_at": s.last_at,
            "message_count": s.message_count,
            "summary": s.summary,
        }
        for s in sessions
    ]


def serve() -> None:
    mcp.run()
