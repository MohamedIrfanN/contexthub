"""Per-session summaries, generated heuristically (no LLM, fully local).

A summary answers "what was this session about?" in one skimmable
paragraph: what the user asked for, what was touched, how it ended.
Stored per session with the message count at generation time, so active
sessions are re-summarized as they grow.

The summaries table records generator="heuristic-v1"; a smarter (LLM)
generator can replace these later by writing a different generator tag.
"""

from __future__ import annotations

import json
import re

from contexthub.schema import Message

GENERATOR = "heuristic-v1"
MAX_INTENT_CHARS = 220
MAX_OUTCOME_CHARS = 220
MAX_FILES_SHOWN = 5

_FILE_KEYS = ("file_path", "path", "notebook_path")
_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.MULTILINE)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _files_touched(messages: list[Message]) -> tuple[list[str], int]:
    seen: dict[str, None] = {}
    for m in messages:
        for call in m.tool_calls:
            raw_input = call.get("input", "")
            if call.get("name") == "apply_patch":
                for path in _PATCH_FILE_RE.findall(raw_input):
                    seen.setdefault(path.strip(), None)
                continue
            if call.get("name") not in ("Edit", "Write", "NotebookEdit"):
                continue
            try:
                args = json.loads(raw_input)
            except (json.JSONDecodeError, TypeError):
                continue
            for key in _FILE_KEYS:
                if isinstance(args.get(key), str):
                    seen.setdefault(args[key], None)
                    break
    basenames = list(dict.fromkeys(p.rsplit("/", 1)[-1] for p in seen))
    return basenames[:MAX_FILES_SHOWN], len(basenames)


def summarize_session(messages: list[Message]) -> str:
    """One-paragraph extractive summary. messages must be in time order."""
    user_msgs = [m for m in messages if m.role == "user" and m.content]
    assistant_msgs = [m for m in messages if m.role == "assistant" and m.content]
    tool_call_count = sum(len(m.tool_calls) for m in messages)

    parts: list[str] = []
    if user_msgs:
        parts.append(f"Asked: {_clip(user_msgs[0].content, MAX_INTENT_CHARS)}")
    files, total_files = _files_touched(messages)
    activity = f"{len(messages)} messages, {tool_call_count} tool calls"
    if files:
        listed = ", ".join(files) + (f", +{total_files - len(files)} more" if total_files > len(files) else "")
        activity += f"; files touched: {listed}"
    parts.append(activity + ".")
    if assistant_msgs:
        parts.append(f"Ended: {_clip(assistant_msgs[-1].content, MAX_OUTCOME_CHARS)}")
    return " ".join(parts)


def summarize_pending(store) -> int:
    """(Re)summarize sessions that are new or grew since last pass."""
    count = 0
    for session_id, message_count in store.sessions_needing_summary():
        messages = store.get_session(session_id)
        store.upsert_summary(session_id, summarize_session(messages), message_count, GENERATOR)
        count += 1
    return count
