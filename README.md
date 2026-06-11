# contexthub

A shared context layer for AI coding agents. Ingests chat history from
Claude Code, Codex CLI, and Gemini CLI into one local SQLite store, and
exposes it back to every agent through an MCP server — so Codex can see
what Claude Code did in a repo, and vice versa.

## How it works

```
provider logs ──> adapters ──> normalizer ──> SQLite (FTS5) ──> MCP server / CLI
(~/.claude, ~/.codex, ~/.gemini)                                      │
        ▲                                                             │
        └────────────── any agent recalls shared context ◄───────────┘
```

- **Adapters** (`src/contexthub/adapters/`) — one parser per provider's
  on-disk format. All emit the same normalized `Message`.
- **Store** (`store.py`) — SQLite + FTS5 full-text index. Single file,
  no server.
- **Watcher** (`watcher.py`) — watchdog-based live ingestion as you chat.
- **MCP server** (`mcp_server.py`) — exposes `search_context`,
  `get_session`, `recent_activity` tools to any MCP-capable agent.
- **CLI** (`cli.py`) — `contexthub ingest | watch | search | serve`.

## Setup

```sh
uv sync
uv run contexthub ingest                  # backfill existing history
uv run contexthub watch                   # keep ingesting live (leave running)
uv run contexthub embed                   # build vectors for semantic search
uv run contexthub search "auth bug"       # keyword search from the terminal
uv run contexthub search --semantic "that login token problem"
uv run contexthub recent                  # recent sessions with summaries
uv run contexthub ui                      # local web UI (127.0.0.1 only)
```

The web UI shows your whole AI history visually: activity charts, a
session timeline grouped by day with summaries, keyword + semantic
search, project/provider/tag filters, full conversation replay, session
tagging, and light/dark mode. Read-only over transcripts by design.

The ⚙ setup & control panel onboards without a terminal (detect tools,
import, build vectors, install services, connect agents via in-app MCP
registration) and tears down the same way: pause/resume the watcher,
disconnect agents, uninstall services, or delete all contexthub data
(type-to-confirm; source transcripts are never touched). Every step
verifies itself by reading real local state.

Secrets (API keys, tokens, JWTs, private keys, env assignments) are
redacted at ingest. Embeddings run fully locally (fastembed ONNX,
bge-small); nothing leaves your machine.

## Sync across machines

No server — any synced folder (iCloud, Syncthing, NAS, git repo) works
as transport. Each machine appends its new messages to `<hostname>.jsonl`
and imports the others'. Idempotent both ways; imported messages get
embedded and summarized by the next hourly refresh.

```sh
uv run contexthub sync ~/Sync/contexthub          # two-way via shared folder
uv run contexthub export bundle.jsonl.gz --full   # or move bundles manually
uv run contexthub import bundle.jsonl.gz
```

## Run as a background service (macOS)

```sh
uv run contexthub service install     # watcher at login + hourly embed
uv run contexthub service status
uv run contexthub service uninstall
```

Services run from a dedicated venv at `~/.contexthub/venv` (launchd
can't read TCC-protected folders like ~/Documents). Re-run
`service install` after pulling code changes. Logs: `~/.contexthub/logs/`.

## Register the MCP server

Claude Code:

```sh
claude mcp add contexthub -- uv run --directory /Users/irfan/Documents/Others/Context contexthub serve
```

Codex CLI (`~/.codex/config.toml`):

```toml
[mcp_servers.contexthub]
command = "uv"
args = ["run", "--directory", "/Users/irfan/Documents/Others/Context", "contexthub", "serve"]
```

Then ask any agent things like "search our shared context for the merkle
tree work" or "what did the other agents do in this repo recently?"

## Status

Working: Claude Code + Codex adapters, SQLite/FTS5 store, secret
redaction at ingest, semantic search (sqlite-vec + local embeddings),
per-session summaries (heuristic, refreshed hourly), backfill, live
watcher, launchd services, cross-machine sync, web UI, MCP server
(search_context / semantic_search / get_session / recent_activity).
Stub: Gemini adapter (no local data to verify against yet).
