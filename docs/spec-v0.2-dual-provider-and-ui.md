# Session Handoff v0.2.0 — Dual Provider & MCP App Settings Panel Specification

## 1. Intent & Why

In v0.1.0, `session-handoff` required every user to configure an external `HANDOFF_API_KEY` via `mcp_config.json` `variables` before the plugin could even be enabled. In v0.2.0, we make `session-handoff` **zero-config out of the box** while giving power users full freedom to switch between:
1. **Antigravity Native Quota (`provider = "antigravity"`, default)**: Uses the official `agy` CLI over UTF-8 `stdin` pipe (zero API key setup, exploits long native context for single-pass arbitration up to 240,000 cleaned chars).
2. **External OpenAI-Compatible / DeepSeek API (`provider = "external"`)**: Zero host quota consumption, tuned larger Stage-2 Map chunks (34,000 chars) for faster and cheaper distillation, with an isolated local `credentials.json` vault (`0600`) managed through a native **MCP App (`ui://session-handoff/settings.html`)** so API keys never enter the LLM chat context.

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Plugin ships **enabled by default** (remove `variables` and `env.HANDOFF_API_KEY` from `mcp_config.json`).
- Bump `plugin.json` to `0.2.0` and pass `agy plugin validate <plugin_dir> --strict` with `0 errors, 0 warnings`.
- Support seamless runtime switching between `provider = "antigravity"` and `provider = "external"` via MCP App panel, `handoff_configure`, and CLI `--provider` / `--agy-model`.
- Provide an official SEP-1865 MCP App (`ui://session-handoff/settings.html`, `text/html;profile=mcp-app`) built with `@modelcontextprotocol/ext-apps` as a single self-contained HTML file (no `node_modules` or `package.json` left in the plugin directory).
- Maintain backward compatibility with all v0.1.0 modules, 4-layer deletion safety locks, and tests (updating `tools/list` expectation for the 3 new v0.2.0 tools while keeping all existing behaviors green).

### Non-Goals
- No third-party reverse proxies, `*2api` bridges, or unofficial token extractors.
- No cloud credential sync.

### Anti-Goals
- Never pass large prompts via CLI `argv` (triggers Windows 32KB `WinError 206`).
- Never leave `node_modules/`, `package.json`, or frontend build artifacts in the plugin directory.
- Never leak plaintext `api_key` in `settings.json`, `handoff_status`, `handoff_open_settings`, `handoff_app_save_config`, `handoff_app_test_provider`, logs, or exceptions.
- Never allow the model to see or call `APP_ONLY` secret-handling tools (`visibility: ["app"]`).

## 3. Out-of-the-Box Packaging (`plugin.json` & `mcp_config.json`)

### 3.1 `plugin.json`
- `"version": "0.2.0"`
- Updated `"description"` highlighting out-of-the-box Antigravity native quota mode + external DeepSeek / OpenAI-compatible API switching and visual MCP App settings panel.
- Keep `"name": "session-handoff"`, `"displayName": "Session Handoff"`, `"logo": "assets/logo.svg"`, and 3 `"suggestedPrompts"` (including `/handoff config`).

### 3.2 `mcp_config.json`
```json
{
  "mcpServers": {
    "handoff": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "${PLUGIN_ROOT}",
        "session-handoff",
        "mcp"
      ]
    }
  }
}
```
- No `variables` and no `env` block: plugin enables immediately upon installation with zero blocking prompts.

## 4. Configuration & Secret Vault (`settings.py`)

### 4.1 Non-Secret Settings (`${PLUGIN_DATA}/settings.json`)
| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `provider` | `"antigravity" \| "external"` | `"antigravity"` | Active distillation engine |
| `agy_model` | `str` | `"gemini-4-hydrogen-medium"` | Passed as `--model` to `agy` when non-empty; empty string follows CLI default |
| `agy_effort` | `str` | `"medium"` | One of `""`, `"none"`, `"low"`, `"medium"`, `"high"`, `"xhigh"`, `"max"` |
| `base_url` | `str` | `"https://api.deepseek.com"` | External OpenAI-compatible API base URL |
| `map_model` | `str` | `"deepseek-chat"` | Stage 2 external Map model |
| `reduce_model` | `str` | `"deepseek-reasoner"` | Stage 3 external Reduce model |
| `export_dir` | `str` | `~/Desktop/Antigravity_Exports` (or `${PLUGIN_DATA}/exports`) | Default backup directory |

### 4.2 Secret Vault (`${PLUGIN_DATA}/credentials.json`)
- Stored separately from `settings.json` with atomic write + `os.chmod(path, 0o600)` (POSIX) and best-effort user-only permissions.
- Schema: `{"api_key": "<secret>"}`. Clearing deletes/empties the stored key.
- `resolve_api_key()` priority:
  1. `HANDOFF_API_KEY` env var
  2. `DEEPSEEK_API_KEY` env var
  3. `OPENAI_API_KEY` env var
  4. `${PLUGIN_DATA}/credentials.json` (`source = "credentials.json"`)
- `mask_api_key(key: str | None) -> str | None`:
  - Returns `None` if empty.
  - If `len(key) >= 10`: returns `f"{key[:3]}••••{key[-4:]}"` (e.g. `sk-••••abcd`).
  - Otherwise: returns `"••••"`.
- `get_status()` returns:
  - `configured_settings`: full non-secret `HandoffSettings` dict
  - `api_key_ready`: `bool`
  - `api_key_env`: `str | None` (kept for v0.1 backward compatibility; env var name or `"credentials.json"`)
  - `api_key_source`: `str | None` (same as `api_key_env`)
  - `api_key_masked`: `str | None`
  - `vault_key_saved`: `bool` (whether `${PLUGIN_DATA}/credentials.json` currently stores a non-empty key)
  - `env_override_active`: `bool` (`True` when an env var overrides `credentials.json`)
  - `agy_cli_ready`: `bool` (via `shutil.which("agy")`)
  - `agy_cli_path`: `str | None`
  - `plugin_data_dir`: `str`
- **Upgrade rule**: When `settings.json` exists without a `provider` key (v0.1.0 -> v0.2.0 upgrade), `provider` defaults cleanly to `"antigravity"` (out-of-the-box native quota); users can switch to `"external"` in one click via the MCP App panel or `handoff_configure(provider="external")`.

## 5. Dual Distillation Engine (`distill/`)

### 5.1 Provider `"antigravity"` (`distill/agy_provider.py`)
- Binary discovery: `shutil.which("agy")` (resolves `agy.exe` / `agy.cmd` on Windows, `agy` on macOS/Linux). Raises `AgyCliError` if unavailable.
- **Empirically Verified Stdin Invocation**:
  - Command: `[agy_bin, "--disable-slash-commands", "--output-format", "text"]`
  - Optional flags: if `agy_model.strip()` is non-empty -> append `["--model", agy_model.strip()]`; if `agy_effort.strip()` is non-empty -> append `["--effort", agy_effort.strip()]`.
  - **Prompt delivery**: Feed full UTF-8 prompt bytes through subprocess `stdin` pipe (never via `argv` and never passing `--print <prompt>`, because Go's `flag` parser consumes the next flag as `--print`'s value and rejects `--print=""`, whereas piping `stdin` with `--output-format text` runs non-interactive print mode cleanly with zero 32KB Windows command-line limit).
  - Async execution via `asyncio.create_subprocess_exec` with timeout (default `180s`), running in `cwd=tempfile.gettempdir()` with env `SESSION_HANDOFF_DISTILL_SUBPROCESS=1` (which `scripts/auto_update.py` checks to short-circuit immediately), capturing UTF-8 `stdout` & `stderr`. The prompt explicitly instructs pure text distillation with zero tool calls. Non-zero exit or empty stdout raises `AgyCliError`.
  - **Backward-compatible `DistillConfig`**: `DistillConfig.provider` defaults to `"external"` when constructed programmatically with `api_key=...`, while `cli.py` and `mcp_server.py` resolve the active provider from `load_settings().provider` (`"antigravity"` by default; in `handle_tool_call("handoff_prepare", ...)` when external `map_runner`/`reduce_runner` test hooks are injected without an explicit `provider`, default to `"external"`).
- **Long-Context Single-Pass vs Large-Window Chunking**:
  - Always runs **Stage 1** (`preprocess_sessions`) first to strip noise, build `AtomicFactIndex`, and extract verbatim `tail_passthrough_text` + `tail_entities`.
  - **Single-Pass Fast Path** (`cleaned_total_chars <= 240_000`, configurable `agy_single_pass_chars = 240_000`):
    - Skip Stage-2 Map (`0` Map calls).
    - Send `[AtomicFactIndex + full cleaned chronological history + verbatim Tail Pass-Through Zone]` in **1** single `agy` global timeline conflict arbitration call using the shared Reduce system prompt.
  - **Large-Window Chunked Path** (`cleaned_total_chars > 240_000`):
    - Split pre-tail history into `~120,000`-char chunks (`agy_chunk_chars = 120_000`), run bounded-concurrency (`Semaphore(2)`) Map calls via `agy` producing structured JSON `ChunkFactCard`s (parsed robustly from JSON or fenced JSON), then 1 Reduce call via `agy`.
  - Always runs **Stage 4** (`verify_and_supplement_provenance` using `agy` as the optional 1-shot supplement runner + `enforce_utf8_byte_budget` `<= max_bytes`).
  - `DistillStats`: `apiCalls` counts total `agy` invocations; `estimatedCostCny = 0.0` (native quota, no external billing); `provider = "antigravity"`.

### 5.2 Provider `"external"` (`distill/stage2_map.py`, `stage3_reduce.py`, `pipeline.py`)
- Default `chunk_target_chars` raised from `14,000` to `34,000` (within 30K–38K target) with `map_concurrency = 5` (configurable 5–6), cutting Map API calls roughly in half on 500KB–1MB transcripts.
- Preserves all DeepSeek protocol rules (`PromptedOutput(ChunkFactCard)` in Map; plain text/Markdown in Reduce with automatic `map_model` fallback on 400/404).

### 5.3 Shared Reduce Arbitration Prompt Enhancements (`stage3_reduce.py`)
Both `antigravity` and `external` Reduce prompts explicitly mandate preserving:
1. Full service domains, HTTP/RPC endpoint paths, and status codes.
2. CLI gate exit codes (e.g., exit `2`, exit `0`).
3. State-transition trigger threshold conditions (e.g., `>= N`, timeout/cooldown values).
4. Unidirectional module dependency direction redlines (e.g., `A -> B`, forbidden reverse imports).
5. Later-Wins conflict arbitration + mandatory `## 2. 🚫 已推翻废案墓碑（严禁复活）`.

### 5.4 CLI Updates (`cli.py`)
- `session-handoff distill`: add `--provider {auto,antigravity,external}` (default `"auto"` -> reads `settings.provider`) and `--agy-model <str>`.
- `session-handoff run` / `lifecycle`: add `--provider {auto,antigravity,external}` (default `"auto"`) and `--agy-model <str>`.
- When effective provider is `"antigravity"`, `distill` and `run` do NOT require an external API key.

## 6. Official MCP App Visual Settings Panel (`mcp_server.py` & `ui/settings.html`)

### 6.1 Server Capabilities & Resources (`mcp_server.py`)
- `initialize` returns `"capabilities": {"tools": {}, "resources": {}}`.
- Resource URI: `UI_SETTINGS_URI = "ui://session-handoff/settings.html"`, `mimeType = "text/html;profile=mcp-app"`.
- `resources/list` returns:
  ```json
  {
    "resources": [
      {
        "uri": "ui://session-handoff/settings.html",
        "name": "Session Handoff Settings",
        "description": "Visual settings panel for switching between Antigravity native quota and external OpenAI-compatible APIs.",
        "mimeType": "text/html;profile=mcp-app",
        "_meta": {
          "ui": { "prefersBorder": false }
        }
      }
    ]
  }
  ```
- `resources/read` with `{"uri": "ui://session-handoff/settings.html"}` returns:
  ```json
  {
    "contents": [
      {
        "uri": "ui://session-handoff/settings.html",
        "mimeType": "text/html;profile=mcp-app",
        "text": "<!DOCTYPE html>..."
      }
    ]
  }
  ```
  (Reads `SESSION_HANDOFF_UI_HTML` if set, otherwise bundled `src/session_handoff/ui/settings.html`.)

### 6.2 MCP Tools (`tools/list` & `tools/call`)
1. **`handoff_open_settings`** (visible to both model and app; all arguments optional, accepts `{}`):
   - `_meta`:
     ```json
     {
       "ui": { "resourceUri": "ui://session-handoff/settings.html" },
       "com.google.antigravity/ui": {
         "entrypoints": [
           { "type": "aux_pane", "title": "Session Handoff" },
           { "type": "global", "title": "Session Handoff" }
         ]
       }
     }
     ```
   - Returns `content` (concise text summary) AND `structuredContent` (full sanitized status dict from `get_status()`).
2. **`handoff_app_save_config`** (`_meta: {"ui": {"visibility": ["app"]}}`, app-only):
   - Inputs: optional `provider`, `agy_model`, `agy_effort`, `base_url`, `map_model`, `reduce_model`, `export_dir`, `api_key`, `clear_api_key` (bool).
   - Saves non-secret fields to `settings.json`; if `clear_api_key` is true, clears `credentials.json`; else if `api_key` is non-empty, saves to `credentials.json` (`0600`).
   - Returns `content` + `structuredContent` with updated sanitized status (NEVER echoes `api_key`).
3. **`handoff_app_test_provider`** (`_meta: {"ui": {"visibility": ["app"]}}`, app-only):
   - Inputs: optional `provider`, `agy_model`, `base_url`, `api_key`.
   - If `provider == "antigravity"`: checks `shutil.which("agy")` and runs `agy --version` (timeout `8s`), returning `{ok, provider, detail, latency_ms}`.
   - If `provider == "external"`: resolves candidate key (`api_key` arg if non-empty, else `resolve_api_key()`), sends `GET {base_url.rstrip('/')}/models` (with `/v1/models` fallback if `/models` 404s? Wait: OpenAI-compatible `base_url` may be `https://api.deepseek.com` or `https://api.openai.com/v1` — try `{base_url.rstrip('/')}/models` with Bearer token, timeout `8s`), returning `{ok, provider, status_code, model_count, latency_ms, detail}`. Never echoes key in error messages.
4. **`handoff_configure`** (model-callable, non-secret only): extended to accept `provider`, `agy_model`, `agy_effort`, `base_url`, `map_model`, `reduce_model`, `export_dir`.
5. **`handoff_status`** & **`handoff_prepare`**: updated for dual-provider support (returns `provider` & `agy_cli_ready`; `handoff_prepare` accepts optional `provider` override and runs either `antigravity` or `external` without requiring an API key in `antigravity` mode).

### 6.3 Single-File Frontend (`src/session_handoff/ui/settings.html`)
- Built in a temporary directory outside the plugin using official `@modelcontextprotocol/ext-apps` + `esbuild --bundle --format=iife` and inlined into `src/session_handoff/ui/settings.html`.
- Registers `app.ontoolresult` and `app.onhostcontextchanged` BEFORE `await app.connect()`.
- Applies `applyDocumentTheme(ctx.theme)` and `applyHostStyleVariables(ctx.styles.variables)` on connect and on theme change, with crisp CSS fallbacks for both light and dark modes.
- UI sections:
  - Header with active provider badge & `agy` CLI / API Key readiness pills.
  - Dual-mode selector cards: **⚡ Antigravity Native Quota** (zero config, `agy` model presets + custom input + reasoning effort) vs **🔑 External OpenAI-Compatible API** (`base_url`, `map_model`, `reduce_model`, password `api_key` input with masked indicator + Clear Key button).
  - Common settings: `export_dir` backup path.
  - Action bar: **Test Connection** (`handoff_app_test_provider`) + **Save Settings** (`handoff_app_save_config`) with inline latency & status feedback.

## 7. Skill Update (`skills/handoff/SKILL.md`)
- Document `/handoff config` (calls `handoff_open_settings({})` to open the visual MCP App panel).
- Update Step 1–2 so `/handoff` checks `handoff_status()`: if `provider == "antigravity"` and `agy_cli_ready` is true, proceed directly to `handoff_prepare` without requiring an API key; if `provider == "external"` and `api_key_ready` is false, open `handoff_open_settings({})` so the user can enter their key privately in the panel.
