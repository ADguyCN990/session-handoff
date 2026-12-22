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

Call `handoff_status` first:
- Default mode is **`provider = "antigravity"`** (uses the official `agy` CLI
  with native quota — zero API key required). If `agy_cli_ready` is `true`,
  proceed directly to Step 2.
- If `provider == "external"` and `api_key_ready` is `false`, call
  `handoff_open_settings({})` so the user can enter their API key privately in
  the visual panel (or switch back to `antigravity`).
- For quick non-secret tweaks in chat (switching `provider`, `agy_model`,
  `base_url`, `export_dir`), you may call `handoff_configure`.

## Step 2: Back Up & Distill (`handoff_prepare`)

Collect the target conversation IDs in **chronological order (oldest first,
latest/current session last)** so the final session enters the lossless Tail
Pass-Through Zone and Later-Wins conflict resolution stays accurate.

Call `handoff_prepare`:
- `conversation_ids`: ordered list of conversation IDs (include
  `$ANTIGRAVITY_CONVERSATION_ID` last when handing off the current session).
- `export_dir`: optional override directory.
- `max_bytes`: optional byte ceiling (default `15360`).
- `provider`: optional `"auto"` | `"antigravity"` | `"external"` override.

Review the returned backup receipts, `HANDOFF.md` path, byte count, and stats.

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
3. **Pinned / Starred Protection**: Conversations with `pinned: true` or
   `starred: true` are never deleted or archived.
4. **Spawn-Before-Delete & `--dry-run`**: Use `--dry-run` first when previewing
   cleanup. Always pass `--project-id "$ANTIGRAVITY_PROJECT_ID"` when available.
