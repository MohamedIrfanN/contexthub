# contexthub

A shared context layer for AI coding agents. Ingests chat history from
Claude Code and Codex CLI into one local SQLite store, and exposes it
back to every agent through an MCP server — so Codex can see what
Claude Code did in a repo, and vice versa. Fully local: no server, no
accounts, nothing leaves your machine.

## Quick start

```sh
uv sync
uv run contexthub ui
```

That opens the web UI at `http://127.0.0.1:8377` (localhost only). On a
fresh machine it boots into the **setup wizard**: five self-verifying
steps — detect your AI tools, import history, build vectors, install
background services, connect your agents (in-app MCP registration). No
other terminal commands needed.

The dashboard shows activity charts, a session timeline grouped by day
with summaries, keyword + semantic search, project/provider/tag filters,
full conversation replay, session tagging, and light/dark mode.
Transcripts are read-only by design — tags are the only mutable thing.

The dashboard's system bar is the one on/off switch (Start/Stop, and
stopped means stopped — it survives reboots). The ⚙ panel holds the
finer controls: connect or disconnect each agent, and the danger zone —
delete all contexthub data (type-to-confirm; uninstalling services is
part of that teardown). Your source transcripts in `~/.claude` and
`~/.codex` are only ever read — never modified, never deleted.

## How it works

```
 ~/.claude          ~/.codex
     │                  │
     ▼                  ▼
  adapters ──> redaction ──> SQLite store ──> hourly refresh adds
  (watcher ingests live)     (FTS5 keyword     embeddings + summaries
                              + sqlite-vec)
                                  │
          ┌───────────────────────┼──────────────────────┐
          ▼                       ▼                      ▼
     MCP server              web UI (:8377)             CLI
  (agents recall          timeline · charts ·      search · recent ·
   shared context)        search · setup wizard    sync · service …
```

- **Adapters** (`src/contexthub/adapters/`) — one parser per provider's
  on-disk format; all emit the same normalized `Message`. Adding a tool
  = one new adapter file.
- **Redaction** (`redact.py`) — API keys, tokens, JWTs, private keys and
  env-style secrets are replaced with `[REDACTED:<kind>]` at ingest;
  nothing downstream ever sees a live credential.
- **Store** (`store.py`) — one SQLite file at `~/.contexthub/contexthub.db`:
  FTS5 keyword index, sqlite-vec vectors, session summaries, tags.
  Stable message ids make every ingest/import idempotent.
- **Semantic search** (`embed.py`) — local fastembed (bge-small ONNX)
  vectors, so "that login token problem" finds "auth header expired".
- **Summaries** (`summarize.py`) — heuristic one-paragraph summary per
  session (intent / files touched / outcome), refreshed as sessions grow.
- **Watcher + services** (`watcher.py`, `service.py`) — live ingestion
  within seconds, installed as launchd agents that start at login.
- **Sync** (`sync.py`) — share context across machines via any synced
  folder.
- **MCP server** (`mcp_server.py`) — tools: `search_context`,
  `semantic_search`, `get_session`, `recent_activity`.
- **Web UI** (`web.py` + `static/`) — the whole system, visual,
  including the setup wizard and control panel.

## CLI reference

Everything the UI does is also a command:

```sh
uv run contexthub start                 # start the background services
uv run contexthub stop                  # stop them until started again (survives reboots)
uv run contexthub status                # one-screen system status
uv run contexthub ingest                # one-shot backfill of all history
uv run contexthub watch                 # live ingestion (foreground)
uv run contexthub embed                 # build vectors for semantic search
uv run contexthub summarize             # (re)summarize new/grown sessions
uv run contexthub refresh               # embed + summarize (the hourly job)
uv run contexthub search "auth bug"     # keyword search
uv run contexthub search --semantic "that login token problem"
uv run contexthub recent                # recent sessions with summaries
uv run contexthub ui [--port N]         # web UI (binds 127.0.0.1 only)
uv run contexthub serve                 # MCP server on stdio
uv run contexthub service install|status|uninstall   # launchd services
uv run contexthub sync <dir>            # two-way sync via a shared folder
uv run contexthub export <file> [--full] / import <file>
```

## Background services (macOS)

`service install` (or the wizard's step 4) sets up two launchd agents:
`com.contexthub.watch` (live ingestion, kept alive, starts at login) and
`com.contexthub.embed` (hourly embed + summarize). They run from a
dedicated venv at `~/.contexthub/venv` because launchd can't read
TCC-protected folders like `~/Documents` — re-run `service install`
after code changes to redeploy. Logs: `~/.contexthub/logs/`.

## Connecting agents (MCP)

Easiest: the wizard's **Connect Claude Code / Connect Codex** buttons.
They use each tool's own CLI when available (`claude mcp add`,
`codex mcp add`) and otherwise merge a single entry into the tool's
config with a timestamped backup first. Restart open agent sessions
afterwards, then ask one: *"what's in my shared context?"*

Manual equivalent (the registered command is the deployed venv binary):

```sh
claude mcp add --scope user contexthub -- ~/.contexthub/venv/bin/contexthub serve
```

```toml
# ~/.codex/config.toml
[mcp_servers.contexthub]
command = "/Users/<you>/.contexthub/venv/bin/contexthub"
args = ["serve"]
```

## Sync across machines

No server — any synced folder (iCloud, Syncthing, NAS, a git repo) is
the transport. Each machine appends its new messages to
`<hostname>.jsonl` and imports the others'. Idempotent both ways; an
`origin` column stops imported messages from echoing back out.
Embeddings and summaries are derived data — the importing machine's
hourly refresh regenerates them. Exports contain only redacted messages.

## Stopping and uninstalling

The ⚙ control panel does all of this clickably; terminal equivalents:

```sh
uv run contexthub stop                                # off until you start again (survives reboots)
uv run contexthub start                               # bring it back
uv run contexthub service uninstall                   # remove the launchd services entirely
claude mcp remove --scope user contexthub             # disconnect Claude Code
codex mcp remove contexthub                           # disconnect Codex
rm -rf ~/.contexthub                                  # delete db, vectors, logs, venv
```

Source transcripts are untouched by all of the above — re-running the
wizard rebuilds everything from them.

## Status

Working: Claude Code + Codex adapters, secret redaction at ingest,
SQLite/FTS5 + sqlite-vec store, semantic search (local embeddings),
per-session summaries, live watcher, launchd services, cross-machine
sync, web UI with setup wizard + control panel, MCP server
(search_context / semantic_search / get_session / recent_activity).
Tests: `uv run pytest`.

Not supported: Gemini / Antigravity — Antigravity encrypts its
conversations at rest, so there is nothing parseable to ingest. If a
readable source appears (an Antigravity export feature, or classic
Gemini CLI checkpoints in ~/.gemini/tmp), support is one adapter file
plus a registry line.
