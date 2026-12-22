---
name: handoff
description: >-
  Distill long multi-session conversations into a compact, conflict-free
  HANDOFF.md (<= 15KB), back up original transcripts fail-closed, switch
  between Antigravity native quota and external APIs via the visual settings
  panel (/handoff config), and safely rotate to a fresh successor session.
---

# Session Handoff (`/handoff`)

Use this skill when the user invokes `/handoff`, `/handoff config`, or asks to
compress, back up, and rotate one or more long conversations into a clean
successor session.

## Fast Path: Visual Settings Panel (`/handoff config`)

If the user invokes `/handoff config` or asks to configure providers, models,
or API keys:
- Call `handoff_open_settings({})` immediately to open the interactive
  **Session Handoff** MCP App settings panel in the side pane.
- Never ask the user to paste an API key into chat. The settings panel saves
  keys directly into `${PLUGIN_DATA}/credentials.json` via app-only tools
  invisible to the model.

## Step 1: Check Provider Readiness (`handoff_status`)

Call `handoff_status` first (zero-dead-end 4-tier routing):
- **L0/L1 (`agy_cli_ready == true`)**: Default `provider = "antigravity"` uses
  the official `agy` CLI (auto-probed via `AGY_CLI_PATH`, `PATH`, and standard
  install locations) with native quota — zero API key required. Proceed directly
  to Step 2.
- **L2 (`agy_cli_ready == false`, `api_key_ready == true`)**: Under auto/default
  routing, `handoff_prepare` automatically falls back to `external` API and
  records `fallback_reason: "agy_cli_not_found"`. Proceed directly to Step 2.
- **L3 (`agy_cli_ready == false`, `api_key_ready == false`)**: No `agy` CLI and
  no external API key are needed! Still proceed directly to Step 2 —
  `handoff_prepare` will complete Lock ① backups + Stage 1 deterministic
  preprocessing and return `mode: "host_distill_required"` for zero-config host
  distillation via `invoke_subagent` (or active session) + `handoff_finalize`.
- If the user explicitly wants external API configuration, call
  `handoff_open_settings({})` so they can enter their API key privately in the
  visual panel. For quick non-secret tweaks in chat, call `handoff_configure`.

## Step 2: Back Up & Distill (`handoff_prepare` -> optional `handoff_finalize`)

Collect the target conversation IDs in **chronological order (oldest first,
latest/current session last)** so the final session enters the lossless Tail
Pass-Through Zone and Later-Wins conflict resolution stays accurate.

Call `handoff_prepare`:
- `conversation_ids`: ordered list of conversation IDs (include
  `$ANTIGRAVITY_CONVERSATION_ID` last when handing off the current session).
- `export_dir`: optional override directory.
- `max_bytes`: optional byte ceiling (default `15360`).
- `provider`: optional `"auto"` | `"antigravity"` | `"external"` override.

Check the returned `mode`:
- If `mode == "completed"`: review the returned backup receipts, `handoff_path`,
  `stats_path`, byte count, and stats, then proceed to Step 3 if rotation is
  requested.
- If `mode == "host_distill_required"` (pure GUI zero-config L3 fallback):
  1. Read `distill_prompt_path` using `invoke_subagent` (preferred, to keep the
     main context clean) or the active host session, and generate a conflict-free
     `HANDOFF.md` draft obeying the prompt's Later-Wins rules and `max_bytes`.
  2. Call `handoff_finalize` (pure-code Stage-4 provenance check & UTF-8 byte
     guard, 0 LLM / 0 network calls) with `draft_markdown`, `bundle_dir`,
     `export_dir`, and `max_bytes`.
  3. If `handoff_finalize` reports `missing_tail_entities`, incorporate the
     missing anchors into the draft and re-call `handoff_finalize` until
     `ok == true`. It writes `<ts>_HANDOFF.md` and `<ts>_HANDOFF_stats.json`
     (`provider: "host_subagent"`) ready for Step 3.

## Step 3: Spawn Successor & Safe Cleanup (`session-handoff run`)

Only if the user asks to spawn a successor session and/or clean up old sessions,
run the CLI with `--prepared-handoff <handoff_path>`:

```bash
uv run --project "$PLUGIN_ROOT" session-handoff run \
  --conv-ids "<id1,id2,...>" \
  --prepared-handoff "<path-to-HANDOFF.md>" \
  --project-id "$ANTIGRAVITY_PROJECT_ID" \
  --spawn-next \
  --next-title "<succinct successor title>" \
  --cleanup none
```

### 4-Layer Safety Rules (Enforced by CLI)
1. **Fail-Closed Backup**: Every target conversation must have a verified,
   non-empty Markdown backup with valid turns before any deletion.
2. **Run-State Guard & `--retire-self`**: Non-self conversations that are not
   `RUN_STATE_IDLE` are never deleted. When retiring the active conversation,
   pass `--retire-self` together with `--spawn-next` so a detached background
   reaper (`reap-self`) waits for `RUN_STATE_IDLE` after your turn finishes.
3. **Pinned / Starred Protection & Explicit `--transfer-pin`**:
   - By default, conversations with `pinned: true` or `starred: true` are never
     deleted or archived (`skipped_protected`).
   - Only when the user explicitly requests transferring the pin to the new
     successor, pass `--transfer-pin` **together with `--spawn-next`**:
     - The Python `ConversationClient` (native UTF-8 JSON) pins the newly
       created successor first (preserving its UTF-8 title).
     - If pinning the successor fails, execution aborts fail-closed without
       unpinning or deleting any old conversation.
     - Only non-starred `pinned` old conversations are unpinned right before
       passing Lock ② (`RUN_STATE_IDLE` / `reap-self`); `starred: true`
       conversations remain strictly protected.
   - **Windows PowerShell 5.1 Warning**: NEVER manually invoke
     `Invoke-RestMethod` with a Chinese/UTF-8 `-Body` against
     `UpdateConversation` in Windows PowerShell 5.1 (its default ANSI/ASCII
     body encoding corrupts CJK titles into `????`). Always use
     `session-handoff run --transfer-pin` (Python `ConversationClient` with
     native UTF-8 JSON).
4. **Spawn-Before-Delete & `--dry-run`**: Use `--dry-run` first when previewing
   cleanup. Always pass `--project-id "$ANTIGRAVITY_PROJECT_ID"` when available.
