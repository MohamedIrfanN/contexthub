"""Secret redaction, applied at ingest time.

Transcripts contain whatever flew through the agents — API keys, tokens,
.env dumps. Every message passes through redact_message() before insert
(the single choke point is ingest.ingest_file), so nothing downstream
(store, search, MCP server) ever sees a live credential.

Patterns are deliberately high-precision: provider-prefixed key formats
and structural matches only. Generic high-entropy detection is avoided —
it false-positives on git SHAs, content hashes, and base64 payloads that
dominate coding transcripts. Matches become "[REDACTED:<kind>]".
"""

from __future__ import annotations

import re

from contexthub.schema import Message

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL)),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("stripe-key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{20,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{25,}")),
    ("env-secret", re.compile(
        r"(?m)^([A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_KEY|APIKEY|PRIVATE_KEY)[A-Z0-9_]*\s*=\s*)\S{8,}$")),
]


def redact(text: str) -> str:
    if not text:
        return text
    for kind, pattern in _PATTERNS:
        if kind == "env-secret":
            text = pattern.sub(rf"\1[REDACTED:{kind}]", text)
        else:
            text = pattern.sub(f"[REDACTED:{kind}]", text)
    return text


def redact_message(message: Message) -> Message:
    """Redact all text-bearing fields in place and return the message."""
    message.content = redact(message.content)
    message.raw = redact(message.raw)
    for call in message.tool_calls:
        if isinstance(call.get("input"), str):
            call["input"] = redact(call["input"])
    return message
