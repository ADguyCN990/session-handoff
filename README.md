# Session Handoff (v0.2.0)

Distill long multi-session conversations into a compact, conflict-free `HANDOFF.md` (`<= 15 KB`), back up original transcripts fail-closed, and rotate safely to a fresh successor session — **zero-config out of the box** with one-click switching between Antigravity native quota and external OpenAI-compatible APIs.

## Highlights

- **Out-of-the-Box Dual Distillation Engines**:
  - **⚡ Antigravity Native Quota (`provider = "antigravity"`, default)**: Uses the official `agy` CLI over a UTF-8 `stdin` pipe (immune to Windows 32 KB `argv` limits), with single-pass long-context arbitration (`<= 240,000` cleaned chars) and automatic `~120,000`-char large-window chunking for giant corpora. Zero API key setup required.
  - **🔑 External OpenAI-Compatible / DeepSeek API (`provider = "external"`)**: Zero host quota consumption, tuned 34 KB concurrent Map chunks (`pydantic-ai-slim[openai]` + `PromptedOutput`) + `deepseek-reasoner` global Later-Wins conflict arbitration (with smooth `map_model` fallback).
- **Official MCP App Visual Settings Panel (`/handoff config`)**:
  - Served via `ui://session-handoff/settings.html` (`text/html;profile=mcp-app`) using `@modelcontextprotocol/ext-apps` as a single self-contained HTML document.
  - Accessible from `/handoff config`, the side-pane `+` menu (`aux_pane`), and the left sidebar (`global`).
  - API keys entered in the panel are saved directly to `${PLUGIN_DATA}/credentials.json` (`0600`) via `APP_ONLY` tools (`visibility: ["app"]`) and never enter the LLM chat context.
- **4-Stage Route B Pipeline + 4-Layer Deletion Safety Locks**:
  - Deterministic Stage-1 noise stripping + Atomic Fact Ledger + verbatim Tail Pass-Through Zone + Stage-4 code-level Provenance coverage verification & UTF-8 byte ceiling guard (`<= 15,360` bytes).
  - Fail-closed non-empty backup verification, `RUN_STATE_IDLE` guard + detached `reap-self`, absolute `pinned`/`starred` protection, spawn-before-delete, and zero-write `--dry-run`.

## CLI Usage

```bash
# Start stdio MCP server
uv run --project . session-handoff mcp

# Offline file distillation (Antigravity native quota or external API)
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --agy-model gemini-4-hydrogen-medium \
  --max-bytes 15360 \
  --stats-json stats.json

# Full lifecycle (backup, distill/reuse, spawn successor, safe cleanup)
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --cleanup delete \
  --dry-run
```

## Development & Verification

```bash
uv sync --group dev
uv run --project . pytest -q
agy plugin validate . --strict
```

## License

MIT
