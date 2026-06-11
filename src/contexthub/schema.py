"""The normalized message schema every adapter emits.

This is the contract of the whole system: adapters parse provider-specific
logs into `Message` objects, the store persists them, and the MCP server
serves them back out. Nothing outside the adapters ever sees a provider's
raw format.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Message:
    id: str                    # stable, deterministic per provider message (dedup key)
    provider: str              # "claude-code" | "codex" | "gemini"
    session_id: str            # provider's session/conversation id
    project_path: str          # absolute repo/cwd the session ran in ("" if unknown)
    role: str                  # "user" | "assistant" | "tool" | "system"
    content: str               # plain text content (tool results may be truncated)
    timestamp: str             # ISO 8601
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw: str = ""              # original log line, kept for re-parsing after format drift

    def to_row(self) -> tuple:
        return (
            self.id,
            self.provider,
            self.session_id,
            self.project_path,
            self.role,
            self.content,
            self.timestamp,
            json.dumps(self.tool_calls) if self.tool_calls else "[]",
            self.raw,
        )


@dataclass
class Session:
    """Lightweight summary of one conversation, derived from its messages."""

    session_id: str
    provider: str
    project_path: str
    started_at: str
    last_at: str
    message_count: int
    summary: str = ""
