"""Local web UI: browse and search the whole store visually.

Read-only over transcripts (history is a record, not a document), with
one mutable feature: session tags. Binds to 127.0.0.1 ONLY — this is the
most complete record of your work anywhere; it must never listen on a
routable interface. Run on demand with `contexthub ui`.

Zero extra dependencies: Starlette, uvicorn and httpx all arrive with
the `mcp` package; charts are hand-drawn SVG in the page.
"""

from __future__ import annotations

import json
import re
from importlib import resources

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from contexthub.schema import Message
from contexthub.store import Store

HOST = "127.0.0.1"
DEFAULT_PORT = 8377

_store: Store | None = None
_embedder = None


def _get_store() -> Store:
    global _store
    from contexthub.store import DEFAULT_DB_PATH
    if _store is not None and not DEFAULT_DB_PATH.exists():
        _store = None  # data was wiped (delete-data); reconnect fresh
    if _store is None:
        _store = Store()
    return _store


def _get_embedder():
    global _embedder
    if _embedder is None:
        from contexthub.embed import Embedder
        _embedder = Embedder()
    return _embedder


def _msg_dict(m: Message) -> dict:
    return {
        "id": m.id, "provider": m.provider, "session_id": m.session_id,
        "project_path": m.project_path, "role": m.role, "content": m.content,
        "timestamp": m.timestamp,
        "tool_calls": [{"name": t.get("name", ""), "input": t.get("input", "")} for t in m.tool_calls],
    }


async def index(request: Request) -> HTMLResponse:
    html = resources.files("contexthub").joinpath("static/index.html").read_text()
    return HTMLResponse(html)


async def api_sessions(request: Request) -> JSONResponse:
    q = request.query_params
    store = _get_store()
    sessions = store.recent_sessions(q.get("project") or None, int(q.get("limit", "100")))
    if q.get("provider"):
        sessions = [s for s in sessions if s.provider == q["provider"]]
    if q.get("tag"):
        tagged = store.tags_for([s.session_id for s in sessions])
        sessions = [s for s in sessions if q["tag"] in tagged.get(s.session_id, [])]
    tags = store.tags_for([s.session_id for s in sessions])
    return JSONResponse([{
        "session_id": s.session_id, "provider": s.provider, "project_path": s.project_path,
        "started_at": s.started_at, "last_at": s.last_at, "message_count": s.message_count,
        "summary": s.summary, "tags": tags.get(s.session_id, []),
    } for s in sessions])


async def api_session_detail(request: Request) -> JSONResponse:
    messages = _get_store().get_session(request.path_params["session_id"])
    return JSONResponse([_msg_dict(m) for m in messages])


async def api_search(request: Request) -> JSONResponse:
    q = request.query_params
    query = q.get("q", "").strip()
    if not query:
        return JSONResponse([])
    store = _get_store()
    project, provider = q.get("project") or None, q.get("provider") or None
    limit = int(q.get("limit", "30"))
    if q.get("mode") == "semantic" and store.vec_enabled:
        results = store.semantic_search(_get_embedder().embed_query(query), project, provider, limit)
    else:
        try:
            results = store.search(query, project, provider, limit)
        except Exception:  # FTS5 syntax errors from raw user input
            words = re.findall(r"\w+", query)
            if not words:
                return JSONResponse([])
            results = store.search(" ".join(f'"{w}"' for w in words), project, provider, limit)
    return JSONResponse([_msg_dict(m) for m in results])


async def api_stats(request: Request) -> JSONResponse:
    return JSONResponse(_get_store().stats())


async def api_projects(request: Request) -> JSONResponse:
    return JSONResponse(_get_store().projects())


async def api_setup_status(request: Request) -> JSONResponse:
    from contexthub import setup_steps
    light = request.query_params.get("light") == "1"
    return JSONResponse(setup_steps.status(_get_store(), light=light))


async def api_setup_run(request: Request) -> JSONResponse:
    from contexthub import setup_steps
    step = request.path_params["step"]
    body = await request.body()
    payload = json.loads(body) if body else None
    if not setup_steps.run_step(step, payload):
        return JSONResponse({"error": f"unknown or unconfirmed step: {step}"}, status_code=400)
    return JSONResponse({"started": step})


async def api_tags(request: Request) -> JSONResponse:
    body = json.loads(await request.body())
    session_id, tag = body.get("session_id", ""), body.get("tag", "").strip()
    if not session_id or not tag:
        return JSONResponse({"error": "session_id and tag required"}, status_code=400)
    store = _get_store()
    if request.method == "DELETE":
        store.remove_tag(session_id, tag)
    else:
        store.add_tag(session_id, tag)
    return JSONResponse({"tags": store.tags_for([session_id]).get(session_id, [])})


app = Starlette(routes=[
    Route("/", index),
    Route("/api/sessions", api_sessions),
    Route("/api/session/{session_id}", api_session_detail),
    Route("/api/search", api_search),
    Route("/api/stats", api_stats),
    Route("/api/projects", api_projects),
    Route("/api/tags", api_tags, methods=["POST", "DELETE"]),
    Route("/api/setup/status", api_setup_status),
    Route("/api/setup/run/{step}", api_setup_run, methods=["POST"]),
])


def serve_ui(port: int = DEFAULT_PORT, open_browser: bool = True) -> None:
    import threading
    import webbrowser

    import uvicorn

    if open_browser:
        threading.Timer(0.8, webbrowser.open, args=(f"http://{HOST}:{port}",)).start()
    print(f"contexthub ui: http://{HOST}:{port}  (Ctrl-C to stop)")
    uvicorn.run(app, host=HOST, port=port, log_level="warning")
