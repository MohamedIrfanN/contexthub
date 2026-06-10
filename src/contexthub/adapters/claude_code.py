"""Claude Code adapter.

Reads session transcripts from ~/.claude/projects/<project-slug>/*.jsonl.
Each line is one JSON event. Only "user" and "assistant" events become
messages — the rest (queue-operation, attachment, ai-title, last-prompt,
system, ...) are UI/harness metadata.

Parsing rules:
  - event "uuid" is the stable message id (prefixed "cc:") — the dedup key
  - "thinking" blocks are skipped: private reasoning, very large
  - "tool_use" blocks land in Message.tool_calls, inputs truncated
  - a user event whose content is only tool_result blocks gets role "tool"
  - tool results and raw lines are truncated to keep the store lean; the
    source transcript on disk stays the system of record
  - sidechain events (isSidechain=true, subagent transcripts) are skipped
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from contexthub.adapters.base import Adapter
from contexthub.schema import Message

MAX_TOOL_RESULT_CHARS = 4_000
MAX_TOOL_INPUT_CHARS = 2_000
MAX_RAW_CHARS = 20_000


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... truncated, {len(text) - limit} chars omitted]"


def _block_text(content: Any) -> str:
    """Flatten a tool_result content payload (str or list of blocks) to text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


class ClaudeCodeAdapter(Adapter):
    name = "claude-code"

    def watch_paths(self) -> list[Path]:
        return [Path.home() / ".claude" / "projects"]

    def matches(self, path: Path) -> bool:
        return path.suffix == ".jsonl" and ".claude/projects" in str(path)

    def parse_file(self, path: Path) -> Iterator[Message]:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            return
        for line in lines:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = self._parse_event(event, line)
            if message is not None:
                yield message

    def _parse_event(self, event: dict, raw_line: str) -> Message | None:
        if not isinstance(event, dict):
            return None
        if event.get("type") not in ("user", "assistant"):
            return None
        if event.get("isSidechain"):
            return None
        payload = event.get("message")
        uuid = event.get("uuid")
        if not isinstance(payload, dict) or not uuid:
            return None

        role = payload.get("role", event["type"])
        content = payload.get("content")
        texts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        saw_tool_result = False

        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text":
                    texts.append(block.get("text", ""))
                elif block_type == "tool_use":
                    tool_calls.append({
                        "id": block.get("id", ""),
                        "name": block.get("name", ""),
                        "input": _truncate(
                            json.dumps(block.get("input", {}), ensure_ascii=False),
                            MAX_TOOL_INPUT_CHARS,
                        ),
                    })
                elif block_type == "tool_result":
                    saw_tool_result = True
                    texts.append(_truncate(_block_text(block.get("content")), MAX_TOOL_RESULT_CHARS))

        text = "\n".join(t for t in texts if t).strip()
        if not text and not tool_calls:
            return None
        if role == "user" and saw_tool_result:
            role = "tool"

        return Message(
            id=f"cc:{uuid}",
            provider=self.name,
            session_id=event.get("sessionId", ""),
            project_path=event.get("cwd", ""),
            role=role,
            content=text,
            timestamp=event.get("timestamp", ""),
            tool_calls=tool_calls,
            raw=_truncate(raw_line, MAX_RAW_CHARS),
        )
