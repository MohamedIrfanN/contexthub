"""Codex CLI adapter.

Reads session rollouts from ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl.
Line types:
  - session_meta: session id, cwd, git info — read once, applied to all messages
  - turn_context: may update cwd mid-session
  - response_item: the conversation. payload.type one of:
      message               -> user/assistant text (content parts input_text/output_text)
      function_call         -> tool call (name, arguments)
      custom_tool_call      -> tool call (name, input)
      function_call_output / custom_tool_call_output -> role "tool" result
      reasoning             -> skipped (encrypted / private)
  - event_msg: UI event stream duplicating response_item content — skipped
    entirely, otherwise every message would ingest twice

Rollout lines carry no per-event uuid, so the stable message id is
"cx:<session_id>:<line_no>" — safe because rollout files are append-only.

Synthetic user payloads (<environment_context>, <user_instructions>,
<turn_aborted>) are skipped: they are harness wrappers, not the human.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from contexthub.adapters.base import Adapter
from contexthub.schema import Message

MAX_TOOL_RESULT_CHARS = 4_000
MAX_TOOL_INPUT_CHARS = 2_000
MAX_RAW_CHARS = 20_000

SYNTHETIC_PREFIXES = ("<environment_context>", "<user_instructions>", "<turn_aborted>")


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... truncated, {len(text) - limit} chars omitted]"


def _parts_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") in ("input_text", "output_text", "text")
        )
    return ""


def _output_text(output: object) -> str:
    """function_call_output payloads wrap text as JSON {"output": ...}."""
    if not isinstance(output, str):
        return ""
    try:
        parsed = json.loads(output)
        if isinstance(parsed, dict) and isinstance(parsed.get("output"), str):
            return parsed["output"]
    except json.JSONDecodeError:
        pass
    return output


class CodexAdapter(Adapter):
    name = "codex"

    def watch_paths(self) -> list[Path]:
        return [Path.home() / ".codex" / "sessions"]

    def matches(self, path: Path) -> bool:
        return path.suffix == ".jsonl" and ".codex/sessions" in str(path)

    def parse_file(self, path: Path) -> Iterator[Message]:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            return
        session_id = path.stem  # fallback until session_meta provides the real id
        cwd = ""
        for line_no, line in enumerate(lines):
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            etype = event.get("type")
            payload = event.get("payload") or {}
            if not isinstance(payload, dict):
                continue

            if etype == "session_meta":
                session_id = payload.get("id", session_id)
                cwd = payload.get("cwd", cwd)
                continue
            if etype == "turn_context":
                cwd = payload.get("cwd", cwd)
                continue
            if etype != "response_item":
                continue

            message = self._parse_item(payload, event.get("timestamp", ""), session_id, cwd, line_no, line)
            if message is not None:
                yield message

    def _parse_item(
        self, item: dict, timestamp: str, session_id: str, cwd: str, line_no: int, raw_line: str
    ) -> Message | None:
        itype = item.get("type")
        role, text, tool_calls = "", "", []

        if itype == "message":
            role = item.get("role", "")
            if role not in ("user", "assistant"):
                return None
            text = _parts_text(item.get("content")).strip()
            if not text or text.startswith(SYNTHETIC_PREFIXES):
                return None
        elif itype in ("function_call", "custom_tool_call"):
            role = "assistant"
            args = item.get("arguments") if itype == "function_call" else item.get("input")
            tool_calls = [{
                "id": item.get("call_id", ""),
                "name": item.get("name", ""),
                "input": _truncate(args if isinstance(args, str) else json.dumps(args), MAX_TOOL_INPUT_CHARS),
            }]
        elif itype in ("function_call_output", "custom_tool_call_output"):
            role = "tool"
            text = _truncate(_output_text(item.get("output")).strip(), MAX_TOOL_RESULT_CHARS)
        else:
            return None

        if not text and not tool_calls:
            return None
        return Message(
            id=f"cx:{session_id}:{line_no}",
            provider=self.name,
            session_id=session_id,
            project_path=cwd,
            role=role,
            content=text,
            timestamp=timestamp,
            tool_calls=tool_calls,
            raw=_truncate(raw_line, MAX_RAW_CHARS),
        )
