from contexthub.schema import Message
from contexthub.store import Store
from contexthub.sync import export_messages, import_messages, sync_dir


def msg(id_, content, provider="claude-code", session="s1"):
    return Message(id=id_, provider=provider, session_id=session, project_path="/repo",
                   role="user", content=content, timestamp="2026-06-11T10:00:00Z",
                   tool_calls=[{"id": "t1", "name": "Bash", "input": "{}"}])


def test_export_import_roundtrip_gz(tmp_path):
    a = Store(tmp_path / "a.db")
    b = Store(tmp_path / "b.db")
    a.insert_messages([msg("m1", "hello from machine A"), msg("m2", "more context")])
    bundle = tmp_path / "a.jsonl.gz"
    assert export_messages(a, bundle) == 2
    assert import_messages(b, bundle) == 2
    assert import_messages(b, bundle) == 0
    got = b.get_session("s1")
    assert [m.id for m in got] == ["m1", "m2"]
    assert got[0].tool_calls == [{"id": "t1", "name": "Bash", "input": "{}"}]
    assert [m.id for m in b.search("hello")] == ["m1"]


def test_export_is_incremental(tmp_path):
    a = Store(tmp_path / "a.db")
    bundle = tmp_path / "out.jsonl"
    a.insert_messages([msg("m1", "first")])
    assert export_messages(a, bundle) == 1
    assert export_messages(a, bundle) == 0
    a.insert_messages([msg("m2", "second")])
    assert export_messages(a, bundle) == 1
    assert len(bundle.read_text().splitlines()) == 2


def test_two_machine_sync_converges(tmp_path):
    a = Store(tmp_path / "a.db")
    b = Store(tmp_path / "b.db")
    shared = tmp_path / "shared"
    a.insert_messages([msg("a1", "work on machine A", provider="claude-code", session="sa")])
    b.insert_messages([msg("b1", "work on machine B", provider="codex", session="sb")])

    r1 = sync_dir(a, shared, machine="mac-a")
    assert r1 == {"exported": 1, "imported": 0}
    r2 = sync_dir(b, shared, machine="mac-b")
    assert r2 == {"exported": 1, "imported": 1}
    r3 = sync_dir(a, shared, machine="mac-a")
    assert r3 == {"exported": 0, "imported": 1}

    for store in (a, b):
        ids = {r[0] for r in store.db.execute("SELECT id FROM messages")}
        assert ids == {"a1", "b1"}
    assert sync_dir(a, shared, machine="mac-a") == {"exported": 0, "imported": 0}


def test_imported_messages_get_embedded_and_summarized(tmp_path):
    a = Store(tmp_path / "a.db")
    b = Store(tmp_path / "b.db")
    a.insert_messages([msg("m1", "a long enough message that qualifies for embedding")])
    bundle = tmp_path / "a.jsonl"
    export_messages(a, bundle)
    import_messages(b, bundle)
    assert len(b.unembedded()) == 1
    assert len(b.sessions_needing_summary()) == 1
