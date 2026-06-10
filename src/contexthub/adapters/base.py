"""Adapter interface.

An adapter knows two things about its provider:
  1. where its session logs live on disk (`watch_paths`)
  2. how to turn one log file into normalized `Message`s (`parse_file`)

Adapters must be defensive: provider log formats drift between releases,
so unknown event types are skipped, never raised.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from contexthub.schema import Message


class Adapter(ABC):
    name: str  # provider id, e.g. "claude-code"

    @abstractmethod
    def watch_paths(self) -> list[Path]:
        """Directories to backfill from and watch for live changes."""

    @abstractmethod
    def matches(self, path: Path) -> bool:
        """True if this adapter can parse the given file."""

    @abstractmethod
    def parse_file(self, path: Path) -> Iterator[Message]:
        """Yield normalized messages from one session log file."""
