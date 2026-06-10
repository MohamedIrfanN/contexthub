import json

from contexthub.adapters.codex import CodexAdapter

META = {"timestamp": "2026-06-10T12:00:00.000Z", "type": "session_meta",
        "payload": {"id": "sess-cx", "cwd": "/tmp/repo"}}


def item(payload, ts="2026-06-10T12:00:01.000Z"):
    return {"timestamp": ts, "type": "response_item", "payload": payload}


def parse(tmp_path, events):
    f = tmp_path / "rollout-2026-06-10T12-00-00-abc.jsonl"
    f.write_text("\n".join(json.dumps(e) for e in events))
    return list(CodexAdapter().parse_file(f))


def test_messages_get_session_and_cwd_from_meta(tmp_path):
    msgs = parse(tmp_path, [
        META,
        item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}),
        item({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hi"}]}),
    ])
    assert [(m.role, m.content) for m in msgs] == [("user", "hello"), ("assistant", "hi")]
    assert all(m.session_id == "sess-cx" and m.project_path == "/tmp/repo" for m in msgs)
    assert msgs[0].id == "cx:sess-cx:1"


def test_tool_calls_and_outputs(tmp_path):
    msgs = parse(tmp_path, [
        META,
        item({"type": "function_call", "name": "shell", "arguments": '{"command":["ls"]}', "call_id": "c1"}),
        item({"type": "function_call_output", "call_id": "c1",
              "output": json.dumps({"output": "file.txt\n", "metadata": {"exit_code": 0}})}),
    ])
    assert msgs[0].role == "assistant"
    assert msgs[0].tool_calls[0]["name"] == "shell"
    assert msgs[1].role == "tool"
    assert msgs[1].content == "file.txt"


def test_skips_synthetic_event_msg_and_reasoning(tmp_path):
    msgs = parse(tmp_path, [
        META,
        item({"type": "message", "role": "user",
              "content": [{"type": "input_text", "text": "<environment_context>\n<cwd>/x</cwd>"}]}),
        item({"type": "reasoning", "summary": [{"type": "summary_text", "text": "thinking"}]}),
        {"timestamp": "t", "type": "event_msg", "payload": {"type": "user_message", "message": "dupe"}},
        item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "real"}]}),
    ])
    assert [m.content for m in msgs] == ["real"]


def test_turn_context_updates_cwd(tmp_path):
    msgs = parse(tmp_path, [
        META,
        {"timestamp": "t", "type": "turn_context", "payload": {"cwd": "/tmp/other"}},
        item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hey"}]}),
    ])
    assert msgs[0].project_path == "/tmp/other"
