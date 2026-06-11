"""CLI entry point: contexthub <command>.

Lifecycle: start | stop | status (one word each — services are the only
persistent parts; the UI and MCP server are on-demand).
Data: ingest | watch | embed | summarize | refresh | search | recent.
Sharing: sync | export | import.  Surfaces: ui | serve.  Admin: service.
"""

from __future__ import annotations

import argparse
import datetime

from contexthub.store import Store


def _age(iso_ts: str) -> str:
    try:
        then = datetime.datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        seconds = (datetime.datetime.now(datetime.timezone.utc) - then).total_seconds()
    except ValueError:
        return "unknown"
    for unit, span in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= span:
            return f"{int(seconds // span)}{unit} ago"
    return "just now"


def format_status(s: dict, newest: str) -> str:
    svc = s["services"]
    watch = svc["states"]["watch"]
    refresh = ("scheduled (hourly)" if svc["states"]["embed"] == "not running"
               else svc["states"]["embed"])
    if svc["paused"]:
        watch = refresh = "paused"
    elif not svc["installed"]:
        watch = refresh = "not installed"
    tick = lambda ok: "✓" if ok else "✗"  # noqa: E731
    emb = s["embeddings"]
    return "\n".join([
        f"services:    watcher {watch} · refresh {refresh}",
        f"store:       {s['history']['messages']:,} messages · newest {_age(newest)}",
        f"embeddings:  {emb['vectors']:,} vectors · {emb['pending']:,} pending",
        f"agents:      claude-code {tick(s['mcp']['claude'])} · codex {tick(s['mcp']['codex'])}",
    ])


def main() -> None:
    parser = argparse.ArgumentParser(prog="contexthub", description="shared context layer for AI coding agents")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start", help="start the background services (install if needed)")
    sub.add_parser("stop", help="stop the background services until started again (survives reboots)")
    sub.add_parser("status", help="one-screen system status")
    sub.add_parser("ingest", help="backfill all provider history")
    sub.add_parser("watch", help="backfill, then ingest live as you chat")
    sub.add_parser("embed", help="embed messages that have no vector yet")
    sub.add_parser("summarize", help="(re)summarize new or grown sessions")
    sub.add_parser("refresh", help="embed + summarize (what the hourly service runs)")
    recent = sub.add_parser("recent", help="recent sessions with summaries")
    recent.add_argument("--project", default=None)
    recent.add_argument("--limit", type=int, default=10)
    export = sub.add_parser("export", help="write messages to a JSONL bundle (.jsonl or .jsonl.gz)")
    export.add_argument("path")
    export.add_argument("--full", action="store_true", help="everything, not just since last export")
    imp = sub.add_parser("import", help="merge a JSONL bundle from another machine")
    imp.add_argument("path")
    syncp = sub.add_parser("sync", help="two-way sync via a shared folder")
    syncp.add_argument("dir")
    ui = sub.add_parser("ui", help="open the local web UI (127.0.0.1 only)")
    ui.add_argument("--port", type=int, default=8377)
    ui.add_argument("--no-browser", action="store_true")
    search = sub.add_parser("search", help="search the store")
    search.add_argument("query")
    search.add_argument("--semantic", action="store_true", help="search by meaning instead of keywords")
    search.add_argument("--project", default=None, help="filter by absolute project path")
    search.add_argument("--provider", default=None, help="claude-code | codex | gemini")
    search.add_argument("--limit", type=int, default=10)
    sub.add_parser("serve", help="start the MCP server (stdio)")
    service = sub.add_parser("service", help="manage launchd background services (macOS)")
    service.add_argument("action", choices=["install", "uninstall", "status"])
    args = parser.parse_args()

    if args.command == "service":
        from contexthub import service as svc
        getattr(svc, args.action)()
        return
    if args.command in ("start", "stop"):
        from contexthub import service as svc
        getattr(svc, args.command)()
        return

    if args.command == "serve":
        from contexthub.mcp_server import serve
        serve()
        return
    if args.command == "ui":
        from contexthub.web import serve_ui
        serve_ui(port=args.port, open_browser=not args.no_browser)
        return

    store = Store()
    if args.command == "status":
        from contexthub.setup_steps import status as setup_status
        newest = store.db.execute("SELECT MAX(timestamp) FROM messages").fetchone()[0] or ""
        print(format_status(setup_status(store), newest))
    elif args.command == "ingest":
        from contexthub.ingest import ingest_all
        for provider, count in ingest_all(store).items():
            print(f"{provider:>12}: {count} new messages")
    elif args.command == "watch":
        from contexthub.watcher import watch
        watch(store)
    elif args.command == "embed":
        from contexthub.embed import embed_pending
        print(f"embedded {embed_pending(store)} new messages")
    elif args.command == "summarize":
        from contexthub.summarize import summarize_pending
        print(f"summarized {summarize_pending(store)} sessions")
    elif args.command == "refresh":
        from contexthub.embed import embed_pending
        from contexthub.summarize import summarize_pending
        print(f"embedded {embed_pending(store)}, summarized {summarize_pending(store)}")
    elif args.command == "recent":
        for s in store.recent_sessions(args.project, args.limit):
            print(f"[{s.provider} | {s.last_at[:10]} | {s.message_count} msgs] {s.project_path}")
            if s.summary:
                print(f"    {s.summary}")
    elif args.command == "export":
        from contexthub.sync import export_messages
        from pathlib import Path
        n = export_messages(store, Path(args.path), incremental=not args.full)
        print(f"exported {n} messages to {args.path}")
    elif args.command == "import":
        from contexthub.sync import import_messages
        from pathlib import Path
        print(f"imported {import_messages(store, Path(args.path))} new messages")
    elif args.command == "sync":
        from contexthub.sync import sync_dir
        from pathlib import Path
        result = sync_dir(store, Path(args.dir))
        print(f"exported {result['exported']}, imported {result['imported']}")
    elif args.command == "search":
        if args.semantic:
            from contexthub.embed import Embedder
            results = store.semantic_search(
                Embedder().embed_query(args.query), args.project, args.provider, args.limit)
        else:
            results = store.search(args.query, args.project, args.provider, args.limit)
        for m in results:
            project = m.project_path.rsplit("/", 1)[-1] or "?"
            snippet = " ".join(m.content.split())[:120]
            print(f"[{m.provider} | {project} | {m.timestamp[:10]} | {m.role}] {snippet}")
            print(f"    session: {m.session_id}")
