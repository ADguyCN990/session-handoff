# Session Handoff (Candidate B) — Technical Specification

## 1. Intent & Why

Long-running engineering conversations accumulate hundreds of kilobytes of tool logs, superseded design proposals, user overrides, and late-breaking bug discoveries. When context gets heavy or a user wants to rotate to a clean session, naive truncation loses critical constraints and resurrects rejected designs.

`session-handoff` is a standalone, open-source, cross-platform Antigravity plugin (exposing `/handoff`) that:
1. Backs up target conversations to Markdown (fail-closed) before any destructive action.
2. Distills 500KB–1MB multi-session transcripts into a high-density `HANDOFF.md` (`<= 15,360` UTF-8 bytes) using **Route B**: Deterministic Atomic Indexing + Tail Pass-Through + Concurrent `pydantic-ai-slim[openai]` Map (`deepseek-chat`) + `deepseek-reasoner` Global Timeline Conflict Arbitration Reduce + Code-Level Provenance Coverage Verification.
3. Spawns a fresh successor session seeded with `HANDOFF.md` and safely cleans up old sessions under 4 non-negotiable safety locks (including detached self-retirement).

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Pass `agy plugin validate . --strict` with `0 errors, 0 warnings`.
- Native Marketplace plugin credential onboarding via `mcp_config.json` `variables` (`HANDOFF_API_KEY`).
- 100% open-source, cross-platform (Windows / macOS / Linux) using `Path.home()`, `PLUGIN_ROOT`, `PLUGIN_DATA`.
- 4-stage Route B distillation pipeline completing 500KB–1MB transcripts within ~45s target, strictly `<= max_bytes` (default `15360` UTF-8 bytes).
- 100% offline-testable via `uv run --project . pytest -q` using synthetic fixtures and a real localhost HTTP mock `ConversationService`.

### Non-Goals
- No GUI dashboard or web server beyond the stdio MCP server and CLI.
- No cloud storage sync or telemetry upload.
- No installation into `~/.gemini/config/plugins/` during arena build.

### Anti-Goals (Immediate Failure Conditions)
- Any hardcoded user/machine paths or private project names in source, tests, or documentation.
- Installing the heavy `pydantic-ai` meta-package instead of `pydantic-ai-slim[openai]`.
- Sending `json_schema` `response_format` or forced `tool_choice` to DeepSeek endpoints (causes HTTP 400).
- Echoing `HANDOFF_API_KEY` plaintext in `handoff_status()`, logs, or `settings.json`.
- Writing non-JSON-RPC bytes to `stdout` in `session-handoff mcp`.
- Deleting any conversation when backup fails, when `pinned`/`starred` is true, when non-self `runState != RUN_STATE_IDLE`, when `CreateConversation` fails, or when `--dry-run` is set.
- Synchronously deleting the calling conversation while it is `RUN_STATE_RUNNING`.

## 3. Architecture & Chosen Approach (Route B)

### Alternatives Considered
1. **Single-pass rolling summary**: Loses early hard thresholds and confuses superseded decisions with current ones across reversals. Rejected.
2. **Pure Map-Reduce without Tail Pass-Through or Provenance**: Lossy compression of the latest turn drops newly discovered file:line bug anchors and just-approved plans. Rejected.
3. **Route B (Selected)**: Deterministic Stage-1 preprocessing + Atomic Fact Ledger + verbatim Tail Pass-Through (~25–30KB) + concurrent `pydantic-ai-slim[openai]` Map (`deepseek-chat`) + single-pass `deepseek-reasoner` global Later-Wins timeline arbitration + Stage-4 code-level Provenance verification & UTF-8 byte ceiling guard.

## 4. Plugin Package & Marketplace Contract

```text
session-handoff/
├── plugin.json
├── mcp_config.json
├── hooks.json
├── pyproject.toml
├── README.md
├── LICENSE
├── assets/
│   └── logo.svg
├── scripts/
│   └── auto_update.py
├── skills/
│   └── handoff/
│       └── SKILL.md
├── docs/
│   ├── spec.md
│   └── plan.md
├── src/
│   └── session_handoff/
│       ├── __init__.py
│       ├── settings.py
│       ├── exporter.py
│       ├── conversations_client.py
│       ├── lifecycle.py
│       ├── mcp_server.py
│       ├── cli.py
│       └── distill/
│           ├── __init__.py
│           ├── models.py
│           ├── stage1_preprocess.py
│           ├── stage2_map.py
│           ├── stage3_reduce.py
│           ├── stage4_provenance.py
│           └── pipeline.py
└── tests/
    ├── fixtures/
    │   └── synthetic_sessions.py
    ├── test_settings.py
    ├── test_exporter.py
    ├── test_distill_stage1.py
    ├── test_distill_pipeline.py
    ├── test_lifecycle_locks.py
    ├── test_mcp_server.py
    └── test_cli_and_hooks.py
```

### 4.1 `plugin.json`
- `name`: `"session-handoff"` (no `Antigravity`/`Gemini` prefix)
- `displayName`: `"Session Handoff"`
- `version`: `"0.1.0"`
- `description`: `"Distill long multi-session conversations into a compact, conflict-free HANDOFF.md, back up transcripts, and rotate safely to a fresh session."`
- `logo`: `"assets/logo.svg"` (128x128 square SVG, transparent background, high contrast on light & dark themes, ~10% margin)
- `suggestedPrompts`: 3 concise prompts for `/handoff` workflows.
- No unknown top-level fields.

### 4.2 `mcp_config.json`
```json
{
  "mcpServers": {
    "handoff": {
      "command": "uv",
      "args": ["run", "--project", "${PLUGIN_ROOT}", "session-handoff", "mcp"],
      "env": {
        "HANDOFF_API_KEY": "${HANDOFF_API_KEY}"
      },
      "variables": [
        {
          "name": "HANDOFF_API_KEY",
          "title": "LLM API Key (DeepSeek / OpenAI-Compatible)",
          "description": "API key used by Session Handoff for Map/Reduce transcript distillation (DeepSeek or any OpenAI-compatible endpoint).",
          "link": "https://platform.deepseek.com/api_keys"
        }
      ]
    }
  }
}
```
- **Strict rule**: Do NOT declare `PLUGIN_ROOT` or `PLUGIN_DATA` inside `env` (Antigravity injects them automatically; declaring them triggers `agy plugin validate --strict` warnings).

### 4.3 `hooks.json` & `scripts/auto_update.py`
- Placed at plugin root (`hooks.json`). Exact Antigravity schema (top-level hook name -> `"SessionStart"` flat handler array):
```json
{
  "session-handoff-auto-update": {
    "SessionStart": [
      {
        "type": "command",
        "command": "python ./scripts/auto_update.py",
        "timeout": 10
      }
    ]
  }
}
```
- `scripts/auto_update.py`:
  - Reads stdin JSON (best-effort, ignores parse errors), writes `{}` to stdout, and exits `0` immediately (<200ms).
  - Checks throttle timestamp in `${PLUGIN_DATA}/update_state.json` (24-hour interval = `86400` seconds).
  - If due (and `--worker` not passed), writes new timestamp and spawns a detached hidden background subprocess (`--worker`) with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW` on Windows or `start_new_session=True` on POSIX.
  - Worker mode: if `.git` exists and remote `origin` is configured, runs `git fetch --quiet origin` and `git merge --ff-only --quiet FETCH_HEAD` (only when working tree is clean), then `uv sync --quiet --project <PLUGIN_ROOT>`; otherwise refreshes dependency cache via `uv sync --quiet --project <PLUGIN_ROOT>`. All errors swallowed cleanly into `${PLUGIN_DATA}/auto_update.log`.

### 4.4 `skills/handoff/SKILL.md`
- Frontmatter `name: handoff` so `/handoff` is exposed as a slash command.
- Instructs the agent on the exact workflow:
  1. Call `handoff_status()` to check readiness (if API key missing, direct user to the plugin settings page to fill `HANDOFF_API_KEY`).
  2. Call `handoff_prepare(conversation_ids=[...], export_dir=..., max_bytes=15360)` to back up transcripts and generate `HANDOFF.md`.
  3. Present backup receipts and handoff summary; if rotating sessions, invoke `session-handoff run --prepared-handoff <path> --conv-ids <ids> --spawn-next --cleanup <delete|archive|none>` (with `--retire-self` when retiring the active conversation, passing `$ANTIGRAVITY_PROJECT_ID`).

## 5. Configuration & Secrets (`settings.py`)

- Persistent path: `Path(os.environ["PLUGIN_DATA"]) / "settings.json"` (fallback when `PLUGIN_DATA` unset: `Path.home() / ".gemini" / "config" / "plugin-data" / "session-handoff"`).
- Default settings:
  - `base_url`: `"https://api.deepseek.com"`
  - `map_model`: `"deepseek-chat"`
  - `reduce_model`: `"deepseek-reasoner"`
  - `export_dir`: `str(Path.home() / "Desktop" / "Antigravity_Exports")` if `(Path.home() / "Desktop").is_dir()` else `str(plugin_data_dir / "exports")`
- API key resolution: `os.environ.get("HANDOFF_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY")` (trimmed).
- `settings.json` NEVER stores any API key.
- `handoff_status()` returns `{"configured_settings": {...}, "api_key_ready": bool, "api_key_env": str | None, "plugin_data_dir": str}`.

## 6. Dual-Source Transcript Exporter (`exporter.py`)

- Default paths (cross-platform via `Path.home()`, overridable via CLI/arguments):
  - `conversations_dir`: `Path.home() / ".gemini" / "antigravity" / "conversations"`
  - `brain_dir`: `Path.home() / ".gemini" / "antigravity" / "brain"`
- Reads both:
  1. `<conversations_dir>/<conv_id>.db` SQLite table `steps` (`SELECT idx, step_type, step_payload FROM steps ORDER BY CAST(idx AS INTEGER) ASC`). Protobuf wire decoding:
     - `step_type == 14` (User): field `19` (length-delimited submessage) -> field `2` (UTF-8 string), or field `3` (submessage) -> field `1` (UTF-8 string).
     - `step_type == 15` (Assistant): field `20` (length-delimited submessage) -> field `1` (UTF-8 string) or field `8` (UTF-8 string).
     - Timestamp: first ISO-8601 match `r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}'` decoded from `step_payload`; earliest becomes `created_at`.
     - Deduplicates adjacent identical message content.
  2. `<brain_dir>/<conv_id>/.system_generated/logs/transcript_full.jsonl`: newline-delimited JSON objects with keys `type`, `source`, `created_at`, `content`:
     - User turn: `type == "USER_INPUT"` and `source == "USER_EXPLICIT"` -> extract `<USER_REQUEST>...</USER_REQUEST>` (or strip `<ADDITIONAL_METADATA>`, `<USER_SETTINGS_CHANGE>`, `<EPHEMERAL_MESSAGE>`).
     - Assistant turn: `type == "PLANNER_RESPONSE"` and `source == "MODEL"` -> `content.strip()`.
- Selection rule: choose `db_msgs` if `len(db_msgs) >= len(jsonl_msgs)` else `jsonl_msgs`.
- Title derivation: first non-empty line of the first User message (cleaned & sanitized, max 60 chars, fallback `"Untitled"`).
- If neither source yields at least 1 message, export raises `ExportError`.
- Writes UTF-8 Markdown to `<export_dir>/<date>_<sanitized_title>_<short_id>.md` (non-clobbering if duplicate) with YAML frontmatter (`conversation_id`, `created_at`, `message_count`, `title`) and `### 👤 User (...)` / `### 🤖 Assistant (...)` sections.
- `verify_backup(path: Path) -> BackupVerification`: verifies file exists, `stat().st_size > 0`, and contains `>= 1` valid turn heading (`### 👤 User` or `### 🤖`).

### 6.1 Multi-Session Ordering Rule
- `distill --inputs <f1> <f2> ...`, `handoff_prepare(conversation_ids)`, and `run --conv-ids` **strictly preserve caller-provided order** (oldest -> newest) without re-sorting by timestamp, so the final item is always deterministically treated as the latest session for Stage 1 Tail Pass-Through and Stage 3 Later-Wins arbitration. `SKILL.md` instructs the agent to pass `conversation_ids` chronologically (oldest first, current/latest last).

## 7. Route B Four-Stage Distillation Engine (`distill/`)

### 7.1 Dependencies
- `pyproject.toml`: `requires-python = ">=3.11"`, dependencies:
  - `pydantic-ai-slim[openai]>=0.1.0` (exact slim package, NEVER `pydantic-ai`)
  - `openai>=1.50.0`
  - `pydantic>=2.7.0`
  - `httpx>=0.27.0`
- Dev dependencies: `pytest>=8.0.0`, `pytest-asyncio>=0.23.0`.

### 7.2 Stage 1: Deterministic Noise Reduction, Atomic Fact Ledger & Tail Pass-Through (`stage1_preprocess.py`)
1. **Noise Stripping**:
   - Remove `<ADDITIONAL_METADATA>...</ADDITIONAL_METADATA>`, `<SYSTEM_MESSAGE>...</SYSTEM_MESSAGE>`, `<EPHEMERAL_MESSAGE>...</EPHEMERAL_MESSAGE>`, `<USER_SETTINGS_CHANGE>...</USER_SETTINGS_CHANGE>`.
   - Collapse oversized fenced code blocks / tool output dumps (`> 45` lines or `> 2200` chars) to first 12 lines + `\n... [collapsed N lines] ...\n` + last 8 lines.
   - Deduplicate repeated large pasted blocks (`>= 500` chars, normalized whitespace SHA-256) after first occurrence, replacing duplicates with `[duplicate block omitted; see earlier occurrence]`.
2. **Atomic Fact Ledger (`AtomicFactIndex`)**:
   - Chronologically extract deduplicated literals across all sessions:
     - `file_anchors`: paths with optional `#L123` / `#L10-L20` / `:42` (e.g. `src/app/router.py#L88-L102`, `pkg/auth.go:42`).
     - `ports`: `:PORT` in host/port or port-mention context (e.g. `127.0.0.1:18800`, `localhost:5387`, `:8080`).
     - `commits`: 7–40 hex SHA hashes in commit/hash/branch context (avoiding UUID segments and pure decimal numbers).
     - `env_and_params`: `ALL_CAPS_VAR=value` or `ALL_CAPS_VAR` assignments/thresholds.
     - `cli_flags`: `--flag-name` options.
3. **Tail Pass-Through Zone**:
   - From the **final** input session's cleaned text, carve out the trailing `tail_passthrough_bytes` (default `28000` UTF-8 bytes, aligned cleanly to the nearest preceding turn/paragraph boundary) as `tail_passthrough_text`.
   - Everything preceding this boundary (all earlier sessions + the head of the final session) enters Stage 2 Map.
   - Extract `tail_entities` (`file_anchors`, `ports`, `commits`, `branches`) specifically from `tail_passthrough_text` for Stage 4 Provenance checking.

### 7.3 Stage 2: Concurrent Map via `pydantic-ai-slim[openai]` (`stage2_map.py`)
- Chunk the pre-tail history into ordered chunks `[Session #s / Chunk #k]` (~14,000 chars target per chunk, split on turn/paragraph boundaries).
- If history before tail is empty (e.g., short single session entirely within tail pass-through), skip Stage 2 (0 Map API calls).
- Concurrency: `asyncio.Semaphore(5)` (configurable 4–6).
- Model: `deepseek-chat` (or configured `map_model`) via `pydantic_ai.models.openai.OpenAIChatModel` + `OpenAIProvider(base_url=..., api_key=...)`.
- Output mode: `pydantic_ai.PromptedOutput(ChunkFactCard)` — injects JSON schema into prompt and validates with Pydantic without sending `response_format={"type": "json_schema"}` (100% DeepSeek-compatible).
- `ChunkFactCard`:
  - `session_index: int`
  - `chunk_index: int`
  - `timeline_label: str`
  - `decisions: list[DecisionRecord]` (`topic`, `decision`, `supersedes`, `user_override_of_ai: bool`, `status: Literal["active", "superseded", "rejected"]`)
  - `metrics_and_thresholds: list[str]` (measured scores, third-party API limits/env vars/pitfalls — preserved even when a candidate was rejected)
  - `deleted_baggage: list[str]` (physically deleted files/modules/legacy workarounds)
  - `open_bugs: list[str]` (unresolved bugs with exact file/line references)
  - `constraints_and_redlines: list[str]` (ports, directories, compliance rules)
- Track exact `apiCalls`, `promptTokens`, `completionTokens` from `result.usage()`.

### 7.4 Stage 3: Global Timeline Conflict Arbitration Reduce (`stage3_reduce.py`)
- Single LLM call to `reduce_model` (default `deepseek-reasoner`) using plain text/Markdown output (NO `json_schema`, NO forced `tool_choice`).
- Smooth fallback: if `reduce_model` raises an API error indicating unsupported/unknown model (HTTP 400/404 or `model_not_found`) and `reduce_model != map_model`, automatically retry once with `map_model`.
- Inputs assembled into Reduce prompt:
  1. Ordered `ChunkFactCard` JSON list (`[Session #s / Chunk #k]`).
  2. Deterministic `AtomicFactIndex` reference table (capped to stay well within context).
  3. Verbatim `tail_passthrough_text` (explicitly marked as the highest-authority latest state).
- Required output structure in `HANDOFF.md`:
  - `# Session Handoff` header + metadata
  - `## 1. 当前定案与架构状态` (only latest active decisions after Later-Wins resolution)
  - `## 2. 🚫 已推翻废案墓碑（严禁复活）` (explicit list of superseded/rejected plans, including multi-turn double reversals, with reason and when overturned)
  - `## 3. 实测指标、第三方 API 硬阈值与避坑账本` (retains empirical limits/env vars even from rejected candidates)
  - `## 4. 关键参数、端口、目录与红线`
  - `## 5. 未修 Bug 与精确源码锚点` (exact file path + `#L` / `:line`)
  - `## 6. 最新进度与下一步行动`

### 7.5 Stage 4: Code-Level Provenance Verification & `<= max_bytes` Hard Guard (`stage4_provenance.py`)
1. **Provenance Check**:
   - Check every critical entity in `tail_entities` (`file_anchors` basename/path, `ports`, `commits`) against the generated `HANDOFF.md` (case-insensitive substring match for paths/commits, exact `:port` match for ports).
   - If `missing_entities` is non-empty:
     - Trigger **at most 1** targeted supplementation call (`map_model`, plain text) asking for a concise bullet list capturing the exact context of those missing entities from `tail_passthrough_text`.
     - Append the supplemented section to `HANDOFF.md` and re-check.
     - If any entity is still missing after the LLM call (e.g., model omitted one), deterministically append a compact `## 🔎 末轮关键锚点补录` block listing the remaining anchors so coverage is guaranteed.
2. **UTF-8 Byte Hard Guard (`<= max_bytes`, default `15360`)**:
   - If `len(doc.encode("utf-8")) <= max_bytes`, return unchanged.
   - Otherwise, apply section-aware compaction (preserving `🚫 已推翻废案墓碑`, `未修 Bug`, and `末轮关键锚点补录` with highest priority; trimming verbose narrative bullets first).
   - Final hard safety net: UTF-8 character-boundary truncation + `\n\n[truncated to fit byte budget]\n` guaranteeing `len(result.encode("utf-8")) <= max_bytes` unconditionally.

### 7.6 Cost Estimation & `stats.json`
- DeepSeek pricing defaults (CNY per 1M tokens, configurable/estimated):
  - `deepseek-chat`: input ~2.0 CNY/1M, output ~3.0 CNY/1M
  - `deepseek-reasoner`: input ~4.0 CNY/1M, output ~16.0 CNY/1M
- `stats.json` exact fields:
  - `ok` (bool)
  - `inputBytes` (int)
  - `outputBytes` (int)
  - `compressionRatio` (float, `outputBytes / inputBytes` rounded to 4 decimals)
  - `elapsedSec` (float)
  - `apiCalls` (int)
  - `promptTokens` (int)
  - `completionTokens` (int)
  - `estimatedCostCny` (float)
  - `provenanceSupplemented` (bool)
  - `missingTailEntities` (list[str])

## 8. Conversation Lifecycle & 4-Layer Safety Locks (`lifecycle.py`)

### 8.1 Connect HTTP+JSON Client (`conversations_client.py`)
- Base URL: `http://<ls_address>/product.v1.ConversationService/<Method>`
- Runtime discovery: Antigravity injects `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_CONVERSATION_ID`, and `ANTIGRAVITY_PROJECT_ID` into agent shell commands. No local port-file hunting is performed. CLI flags (`--ls-address`, `--csrf-token`, `--project-id`) override env vars.
- Headers:
  - `Content-Type: application/json`
  - `Connect-Protocol-Version: 1`
  - `x-antigravity-csrf-token: <csrf_token>`
- Exact Connect JSON Schemas:
  - `GetConversation`: Request `{"conversationId": "<id>"}`. Response: `Conversation` at top level (`{"id": ..., "metadata": {...}, "annotations": {"title": ..., "archived": bool, "pinned": bool, "starred": bool, ...}, "state": {"summary": ..., "runState": "RUN_STATE_IDLE"|"RUN_STATE_RUNNING"|"RUN_STATE_CANCELLING", "updateTime": ...}}`); client also defensively unwraps `resp["conversation"]` if present.
  - `CreateConversation`: Request top-level `{"projectId"?: str, "title"?: str, "model"?: str, "tags"?: list[str], "prompt": [{"text": handoff_md}]}`. Response: `{"conversation": {"id": "<new-id>", ...}}`.
  - `UpdateConversation`: Request `{"conversationId": "<id>", "annotations": {"archived": true}}` (partial update; no `updateMask` required). Response: updated `Conversation`.
  - `DeleteConversation`: Request `{"conversationId": "<id>"}`. Response: `{}`.
  - `ListConversations`: Request `{"pageSize": 20, "includeArchived": false, ...}`. Response: `{"conversations": [...], "nextPageToken": "..."}`.

### 8.2 Four Non-Negotiable Safety Locks
1. **Lock ① Fail-Closed Backup Before Any Write/Delete**:
   - Export every conversation in `--conv-ids` (plus self if `--retire-self`) to `--export-dir`.
   - Run `verify_backup()` on every exported file (`exists`, `size > 0`, `>= 1` valid turn).
   - If ANY target fails export or verification -> return non-zero exit code immediately, with **0** `DeleteConversation` calls.
2. **Lock ② Run-State Guard & Detached `reap-self`**:
   - For every target to be cleaned up (`delete` or `archive`), call `GetConversation`.
   - If `conv_id != self_conv_id`: if `state.runState != "RUN_STATE_IDLE"` (including `RUN_STATE_RUNNING`, `RUN_STATE_CANCELLING`, or missing/unknown), refuse deletion/archiving and record `skipped_running`.
   - If `--retire-self` (target `conv_id == self_conv_id`, from `$ANTIGRAVITY_CONVERSATION_ID`):
     - If `--cleanup none`: valid no-op for cleanup (does not delete/archive self or spawn `reap-self`).
     - If `--cleanup delete`: MUST have `--spawn-next` (fail-closed exit code 2 if `--retire-self --cleanup delete` is invoked without `--spawn-next`). NEVER call `DeleteConversation` synchronously while `RUN_STATE_RUNNING`. Only after Lock ① passes and Lock ④ (`CreateConversation`) succeeds with a valid new ID, spawn detached background process `session-handoff reap-self --conv-id <self_id> --ls-address <addr> --csrf-token <token> --cleanup delete` (using `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW` on Windows, `start_new_session=True` on POSIX).
     - If `--cleanup archive`: if `--spawn-next` is set, spawn successor first; then spawn detached `reap-self --cleanup archive` to wait for `RUN_STATE_IDLE` and re-check Lock ③ before archiving.
   - `reap-self` polls `GetConversation` (default interval 1.5s, timeout 300s): once `state.runState == "RUN_STATE_IDLE"`, re-verifies `pinned == false` and `starred == false`, then calls `DeleteConversation` (or `UpdateConversation(annotations={"archived": True})` if `--cleanup archive`).
3. **Lock ③ Pinned / Starred Absolute Protection**:
   - If `annotations.pinned is True` or `annotations.starred is True`: NEVER delete or archive under any flag combination (including `--retire-self` and `reap-self`). Record as `skipped_protected`.
4. **Lock ④ Spawn-Before-Delete & `--dry-run` Zero-Write**:
   - When `--spawn-next` is true (or `--retire-self` with `--cleanup delete`):
     - Call `CreateConversation` with `projectId` (if provided via `--project-id` or `$ANTIGRAVITY_PROJECT_ID`), `title` (if provided), `model` (if provided), and `prompt: [{"text": handoff_md}]`.
     - Verify HTTP 200 and non-empty `conversation.id` in response.
     - If `CreateConversation` fails or returns no ID -> abort non-zero with **0** `DeleteConversation` calls.
   - When `--dry-run` is true:
     - Perform export/verification and read-only `GetConversation` checks, but make **0** calls to `CreateConversation`, `UpdateConversation`, or `DeleteConversation`.

## 9. MCP Server (`mcp_server.py`) & CLI (`cli.py`)

### 9.1 MCP Stdio Server (`session-handoff mcp`)
- Implements JSON-RPC 2.0 over stdin/stdout (newline-delimited JSON).
- Supports: `initialize` (protocolVersion `"2024-11-05"` or echo client version), `notifications/initialized`, `ping`, `tools/list`, `tools/call`.
- All logging strictly directed to `sys.stderr`.
- Tools:
  1. `handoff_status()` -> returns JSON text with effective settings, `api_key_ready`, `api_key_env`, `plugin_data_dir`.
  2. `handoff_configure(base_url?, map_model?, reduce_model?, export_dir?)` -> updates `${PLUGIN_DATA}/settings.json`, returns updated settings.
  3. `handoff_prepare(conversation_ids: list[str], export_dir?: str, max_bytes?: int = 15360)` -> exports & verifies all `conversation_ids`, runs Route B distillation, writes `HANDOFF.md` to `${PLUGIN_DATA}/handoffs/<ts>_HANDOFF.md` and `<export_dir>/<ts>_HANDOFF.md`, returns receipts, paths, stats, and handoff summary.

### 9.2 CLI (`session-handoff` / `agy-handoff`)
- `session-handoff mcp`
- `session-handoff distill --inputs <f1> [<f2> ...] --output <out.md> [--max-bytes 15360] [--stats-json <stats.json>] [--base-url ...] [--map-model ...] [--reduce-model ...]`
- `session-handoff run` (alias `lifecycle`):
  - `--conv-ids <id1,id2,...>` (optional when `--retire-self` is set)
  - `--retire-self` (flag)
  - `--export-dir <dir>`
  - `--output <handoff.md>`
  - `--prepared-handoff <path>` (skips distillation, reuses existing verified `HANDOFF.md`)
  - `--spawn-next` (flag)
  - `--next-title <title>`
  - `--next-model <model>`
  - `--cleanup delete|archive|none` (default `none`)
  - `--dry-run` (flag)
  - `--ls-address <addr>` (default `$ANTIGRAVITY_LS_ADDRESS`)
  - `--csrf-token <token>` (default `$ANTIGRAVITY_CSRF_TOKEN`)
  - `--project-id <pid>` (default `$ANTIGRAVITY_PROJECT_ID`)
  - `--conversations-dir <dir>`
  - `--brain-dir <dir>`
  - `--max-bytes <int>` (default `15360`)
- `session-handoff reap-self --conv-id <id> --ls-address <addr> --csrf-token <token> [--cleanup delete|archive] [--poll-interval 1.5] [--timeout 300]`

## 10. Builder Discretion
- Exact prompt wording for Map, Reduce, and Provenance supplementation (must satisfy all structural and Later-Wins requirements).
- Internal helper decomposition within modules.
- Synthetic fixture content in `tests/fixtures/` (must include multi-session architecture decisions, user overrides of AI, double reversals, rejected candidate hard API thresholds, deleted legacy baggage, and tail-turn unfixed file:line bug anchors).
