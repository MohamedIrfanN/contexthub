"""Adapter registry. Adding a provider = write one module, register it here."""

from contexthub.adapters.base import Adapter
from contexthub.adapters.claude_code import ClaudeCodeAdapter
from contexthub.adapters.codex import CodexAdapter
from contexthub.adapters.gemini import GeminiAdapter

ALL_ADAPTERS: list[Adapter] = [
    ClaudeCodeAdapter(),
    CodexAdapter(),
    GeminiAdapter(),
]


def adapter_for(path) -> Adapter | None:
    for adapter in ALL_ADAPTERS:
        if adapter.matches(path):
            return adapter
    return None
