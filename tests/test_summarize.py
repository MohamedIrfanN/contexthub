import json

from contexthub.schema import Message
from contexthub.store import Store
from contexthub.summarize import summarize_pending, summarize_session


def msg(id_, content, role="user", session="s1", ts="2026-06-10T12:00:00Z", tool_calls=None):
    return Message(id=id_, provider="claude-code", session_id=session, project_path="/tmp/repo",
                   role=role, content=content, timestamp=ts, tool_calls=tool_calls or [])


def test_summary_has_intent_activity_outcome():
    summary = summarize_session([
        msg("m1", "please fix the login bug in auth.py"),
        msg("m2", "Fixed by refreshing the token before expiry.", role="assistant",
            tool_calls=[{"id": "t", "name": "Edit", "input": json.dumps({"file_path": "/repo/src/auth.py"})}]),
    ])
    assert summary.startswith("Asked: please fix the login bug")
    assert "2 messages, 1 tool calls" in summary
    assert "files touched: auth.py" in summary
    assert summary.endswith("Ended: Fixed by refreshing the token before expiry.")


def test_files_from_apply_patch_and_dedup():
    patch = "*** Begin Patch\n*** Update File: src/a.py\n*** Update File: src/a.py\n*** Add File: src/b.py\n*** End Patch"
    summary = summarize_session([
        msg("m1", "do it"),
        msg("m2", "done", role="assistant",
            tool_calls=[{"id": "t", "name": "apply_patch", "input": patch}]),
    ])
    assert "files touched: a.py, b.py" in summary


def test_long_intent_clipped():
    summary = summarize_session([msg("m1", "word " * 200)])
    assert len(summary) < 400 and "…" in summary


def test_summarize_pending_and_regrowth(tmp_path):
    store = Store(tmp_path / "t.db")
    store.insert_messages([msg("m1", "first ask of a reasonable length")])
    assert summarize_pending(store) == 1
    assert summarize_pending(store) == 0  # nothing changed
    store.insert_messages([msg("m2", "follow-up message", ts="2026-06-10T12:05:00Z")])
    assert summarize_pending(store) == 1  # session grew -> resummarized
    assert "first ask" in store.recent_sessions()[0].summary
