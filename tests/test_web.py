import pytest
from starlette.testclient import TestClient

import contexthub.web as web
from contexthub.schema import Message
from contexthub.store import Store


def msg(id_, content, role="user", session="s1", project="/repo/alpha", provider="claude-code",
        ts="2026-06-11T10:00:00Z"):
    return Message(id=id_, provider=provider, session_id=session, project_path=project,
                   role=role, content=content, timestamp=ts)


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = Store(tmp_path / "web.db")
    store.insert_messages([
        msg("m1", "please fix the login bug for me"),
        msg("m2", "Fixed the login bug.", role="assistant"),
        msg("m3", "unrelated pasta recipe chat", session="s2", project="/repo/beta", provider="codex",
            ts="2026-06-10T09:00:00Z"),
    ])
    monkeypatch.setattr(web, "_store", store)
    return TestClient(web.app)


def test_index_serves_html(client):
    r = client.get("/")
    assert r.status_code == 200 and "contexthub" in r.text


def test_sessions_with_filters(client):
    assert len(client.get("/api/sessions").json()) == 2
    only = client.get("/api/sessions", params={"provider": "codex"}).json()
    assert [s["session_id"] for s in only] == ["s2"]
    only = client.get("/api/sessions", params={"project": "/repo/alpha"}).json()
    assert [s["session_id"] for s in only] == ["s1"]


def test_session_detail_and_search(client):
    detail = client.get("/api/session/s1").json()
    assert [m["role"] for m in detail] == ["user", "assistant"]
    hits = client.get("/api/search", params={"q": "login bug"}).json()
    assert {m["session_id"] for m in hits} == {"s1"}
    assert client.get("/api/search", params={"q": ""}).json() == []
    assert client.get("/api/search", params={"q": 'bad"fts(syntax'}).json() == []


def test_stats_and_projects(client):
    s = client.get("/api/stats").json()
    assert s["messages"] == 3 and s["sessions"] == 2 and s["projects"] == 2
    assert s["providers"] == {"claude-code": 2, "codex": 1}
    assert s["per_day"]["2026-06-11"] == 2
    assert client.get("/api/projects").json() == ["/repo/alpha", "/repo/beta"]


def test_tag_lifecycle(client):
    r = client.post("/api/tags", json={"session_id": "s1", "tag": " Auth-Work "})
    assert r.json()["tags"] == ["auth-work"]
    sessions = client.get("/api/sessions", params={"tag": "auth-work"}).json()
    assert [s["session_id"] for s in sessions] == ["s1"]
    r = client.request("DELETE", "/api/tags", json={"session_id": "s1", "tag": "auth-work"})
    assert r.json()["tags"] == []
    assert client.post("/api/tags", json={"session_id": "", "tag": ""}).status_code == 400
