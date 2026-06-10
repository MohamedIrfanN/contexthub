"""CLI entry point: contexthub <command>.

Commands:
    ingest   one-shot backfill of all provider history
    watch    live ingestion (runs backfill first, then watches)
    search   query the store from the terminal
    serve    start the MCP server (stdio)
"""

from __future__ import annotations

import argparse

from contexthub.store import Store


def main() -> None:
    parser = argparse.ArgumentParser(prog="contexthub", description="shared context layer for AI coding agents")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ingest", help="backfill all provider history")
    sub.add_parser("watch", help="backfill, then ingest live as you chat")
    search = sub.add_parser("search", help="full-text search the store")
    search.add_argument("query")
    search.add_argument("--project", default=None, help="filter by absolute project path")
    search.add_argument("--provider", default=None, help="claude-code | codex | gemini")
    search.add_argument("--limit", type=int, default=10)
    sub.add_parser("serve", help="start the MCP server (stdio)")
    args = parser.parse_args()

    if args.command == "serve":
        from contexthub.mcp_server import serve
        serve()
        return

    store = Store()
    if args.command == "ingest":
        from contexthub.ingest import ingest_all
        for provider, count in ingest_all(store).items():
            print(f"{provider:>12}: {count} new messages")
    elif args.command == "watch":
        from contexthub.watcher import watch
        watch(store)
    elif args.command == "search":
        for m in store.search(args.query, args.project, args.provider, args.limit):
            project = m.project_path.rsplit("/", 1)[-1] or "?"
            snippet = " ".join(m.content.split())[:120]
            print(f"[{m.provider} | {project} | {m.timestamp[:10]} | {m.role}] {snippet}")
            print(f"    session: {m.session_id}")
