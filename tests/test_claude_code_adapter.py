import json

from contexthub.adapters.claude_code import ClaudeCodeAdapter

BASE = {
    "sessionId": "sess-1",
    "cwd": "/tmp/myrepo",
    "timestamp": "2026-06-10T12:00:00.000Z",
}


def make_event(type_, uuid, content, **extra):
    return {**BASE, "type": type_, "uuid": uuid, "message": {"role": type_, "content": content}, **extra}


def write_transcript(tmp_path, events):
    f = tmp_path / "abc.jsonl"
    f.write_text("\n".join(json.dumps(e) for e in events))
    return f


def parse(tmp_path, events):
    return list(ClaudeCodeAdapter().parse_file(write_transcript(tmp_path, events)))


def test_user_and_assistant_messages(tmp_path):
    msgs = parse(tmp_path, [
        make_event("user", "u1", "fix the bug"),
        make_event("assistant", "a1", [
            {"type": "thinking", "thinking": "private"},
            {"type": "text", "text": "On it."},
        ]),
    ])
    assert [(m.role, m.content) for m in msgs] == [("user", "fix the bug"), ("assistant", "On it.")]
    assert msgs[0].id == "cc:u1"
    assert msgs[0].session_id == "sess-1"
    assert msgs[0].project_path == "/tmp/myrepo"
    assert "private" not in msgs[1].content


def test_tool_use_and_tool_result(tmp_path):
    msgs = parse(tmp_path, [
        make_event("assistant", "a1", [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}},
        ]),
        make_event("user", "u1", [
            {"type": "tool_result", "tool_use_id": "t1", "content": "file.txt"},
        ]),
    ])
    assert msgs[0].tool_calls == [{"id": "t1", "name": "Bash", "input": '{"command": "ls"}'}]
    assert msgs[1].role == "tool"
    assert msgs[1].content == "file.txt"


def test_skips_metadata_sidechains_and_garbage(tmp_path):
    events = [
        {"type": "ai-title", "aiTitle": "x", "sessionId": "sess-1"},
        make_event("user", "u1", "real", isSidechain=True),
        make_event("user", "u2", "kept"),
    ]
    f = write_transcript(tmp_path, events)
    f.write_text(f.read_text() + "\nnot json at all\n")
    msgs = list(ClaudeCodeAdapter().parse_file(f))
    assert [m.content for m in msgs] == ["kept"]


def test_truncates_huge_tool_results(tmp_path):
    msgs = parse(tmp_path, [
        make_event("user", "u1", [
            {"type": "tool_result", "tool_use_id": "t1", "content": "x" * 50_000},
        ]),
    ])
    assert len(msgs[0].content) < 5_000
    assert "truncated" in msgs[0].content


def test_matches_only_claude_transcripts(tmp_path):
    from pathlib import Path
    a = ClaudeCodeAdapter()
    assert a.matches(Path.home() / ".claude/projects/-x/abc.jsonl")
    assert not a.matches(Path.home() / ".codex/sessions/2026/r.jsonl")
    assert not a.matches(Path.home() / ".claude/projects/-x/notes.txt")
