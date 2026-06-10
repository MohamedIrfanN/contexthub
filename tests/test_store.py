from contexthub.schema import Message
from contexthub.store import Store


def msg(id_, content, role="user", session="s1", project="/tmp/repo", provider="claude-code", ts="2026-06-10T12:00:00Z"):
    return Message(id=id_, provider=provider, session_id=session, project_path=project,
                   role=role, content=content, timestamp=ts)


def make_store(tmp_path):
    return Store(tmp_path / "test.db")


def test_insert_is_idempotent(tmp_path):
    store = make_store(tmp_path)
    batch = [msg("m1", "hello world"), msg("m2", "second")]
    assert store.insert_messages(batch) == 2
    assert store.insert_messages(batch) == 0


def test_fts_search_with_filters(tmp_path):
    store = make_store(tmp_path)
    store.insert_messages([
        msg("m1", "fix the auth token bug", project="/a"),
        msg("m2", "auth flow diagram", project="/b", provider="codex"),
        msg("m3", "unrelated cooking recipe", project="/a"),
    ])
    assert {m.id for m in store.search("auth")} == {"m1", "m2"}
    assert [m.id for m in store.search("auth", project_path="/a")] == ["m1"]
    assert [m.id for m in store.search("auth", provider="codex")] == ["m2"]
    assert store.search("nonexistentterm") == []


def test_search_survives_deletes(tmp_path):
    store = make_store(tmp_path)
    store.insert_messages([msg("m1", "alpha"), msg("m2", "beta")])
    with store.db:
        store.db.execute("DELETE FROM messages WHERE id='m1'")
    assert store.search("alpha") == []
    assert [m.id for m in store.search("beta")] == ["m2"]


def test_get_session_ordered(tmp_path):
    store = make_store(tmp_path)
    store.insert_messages([
        msg("m2", "later", ts="2026-06-10T12:01:00Z"),
        msg("m1", "earlier", ts="2026-06-10T12:00:00Z"),
        msg("x1", "other session", session="s2"),
    ])
    assert [m.content for m in store.get_session("s1")] == ["earlier", "later"]


def test_recent_sessions(tmp_path):
    store = make_store(tmp_path)
    store.insert_messages([
        msg("m1", "a", session="s1", ts="2026-06-10T10:00:00Z"),
        msg("m2", "b", session="s1", ts="2026-06-10T11:00:00Z"),
        msg("m3", "c", session="s2", project="/other", ts="2026-06-10T12:00:00Z"),
    ])
    sessions = store.recent_sessions()
    assert [s.session_id for s in sessions] == ["s2", "s1"]
    assert sessions[1].message_count == 2
    assert [s.session_id for s in store.recent_sessions(project_path="/other")] == ["s2"]


def test_file_tracking(tmp_path):
    store = make_store(tmp_path)
    f = tmp_path / "log.jsonl"
    f.write_text("line\n")
    assert not store.file_unchanged(f)
    store.mark_ingested(f)
    assert store.file_unchanged(f)
    f.write_text("line\nmore\n")
    assert not store.file_unchanged(f)


def test_tool_calls_roundtrip(tmp_path):
    store = make_store(tmp_path)
    m = msg("m1", "ran a tool")
    m.tool_calls = [{"id": "t1", "name": "Bash", "input": "{}"}]
    store.insert_messages([m])
    assert store.get_session("s1")[0].tool_calls == [{"id": "t1", "name": "Bash", "input": "{}"}]
