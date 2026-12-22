# Session Handoff

Distill long multi-session conversations into a compact, conflict-free `HANDOFF.md` (`<= 15 KB`), back up original transcripts fail-closed, and rotate safely to a fresh successor session.

## Highlights

- **Native Plugin Credential Onboarding**: Configure `HANDOFF_API_KEY` directly in the plugin settings UI via `mcp_config.json` `variables`. Secrets are never written to `settings.json` or echoed by `handoff_status`.
- **4-Stage Distillation Pipeline (Route B)**:
  1. **Deterministic Preprocessing**: Strips metadata/system noise, folds oversized tool dumps and duplicate blocks, builds an Atomic Fact Ledger (file:line anchors, ports, commit SHAs, env vars, CLI flags), and carves out a verbatim Tail Pass-Through Zone (~28 KB) from the latest session.
  2. **Concurrent Map (`pydantic-ai-slim[openai]` + `deepseek-chat`)**: Extracts structured `ChunkFactCard`s concurrently using DeepSeek-compatible `PromptedOutput` (never sends `json_schema` `response_format`).
  3. **Global Timeline Arbitration (`deepseek-reasoner`)**: Resolves cross-session reversals with Later-Wins semantics, preserves rejected plans in a dedicated tombstone section (`🚫 已推翻废案墓碑`), retains empirical API thresholds, and falls back smoothly to `map_model` if a custom provider lacks a reasoner model.
  4. **Code-Level Provenance & Byte Guard**: Verifies tail-session file/port/commit coverage, runs at most 1 targeted supplementation pass if anything is missed, and enforces `<= max_bytes` (default `15,360` UTF-8 bytes).
- **4-Layer Deletion Safety Locks**:
  1. Fail-closed non-empty Markdown backup verification before any deletion.
  2. Run-state guard (`RUN_STATE_IDLE` required for non-self targets) + detached background `reap-self` for retiring the active conversation.
  3. Absolute protection for `pinned` and `starred` conversations.
  4. Spawn-before-delete verification and zero-write `--dry-run` mode.

## CLI Usage

```bash
# Start stdio MCP server
uv run --project . session-handoff mcp

# Offline file distillation
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --max-bytes 15360 \
  --stats-json stats.json

# Full lifecycle (backup, distill/reuse, spawn successor, safe cleanup)
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --cleanup delete \
  --dry-run
```

## Development & Testing

```bash
uv sync --group dev
uv run --project . pytest -q
agy plugin validate . --strict
```

## License

MIT
