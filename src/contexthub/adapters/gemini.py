"""Gemini CLI adapter.

Reads chat checkpoints from ~/.gemini/tmp/<project-hash>/ JSON files.

STEP 2 of the build plan (alongside codex).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from contexthub.adapters.base import Adapter
from contexthub.schema import Message


class GeminiAdapter(Adapter):
    name = "gemini"

    def watch_paths(self) -> list[Path]:
        return [Path.home() / ".gemini" / "tmp"]

    def matches(self, path: Path) -> bool:
        return path.suffix == ".json" and ".gemini/tmp" in str(path)

    def parse_file(self, path: Path) -> Iterator[Message]:
        raise NotImplementedError("step 2: implement after claude-code")
