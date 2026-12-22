# Session Handoff (`v0.2.2`)

<p align="center">
  <strong>English</strong> ·
  <a href="./README.zh-CN.md">简体中文</a> ·
  <a href="./README.zh-TW.md">繁體中文</a> ·
  <a href="./README.ja.md">日本語</a> ·
  <a href="./README.ko.md">한국어</a>
</p>

> Distill long multi-session AI conversations into a compact, conflict-free `HANDOFF.md` (`<= 15 KB`), back up original transcripts fail-closed, and rotate safely to a fresh successor session — **zero-config out of the box** for **Antigravity** and **DeepSeek Harness (`dsh`)**.

<details>
<summary>🇨🇳 中文速览 / Chinese Quick Overview（点击展开 · 适配插件 Overview 单页视图）</summary>

### 核心能力（v0.2.2）
- **开箱即用双蒸馏引擎**：
  - **⚡ Antigravity 原生额度（`provider = "antigravity"`，默认）**：通过官方 `agy` CLI 的 UTF-8 `stdin` 管道执行（规避 Windows 32 KB `argv` 限制），支持 `<= 240,000` 清洗字符单次全局仲裁与大语料 `~120,000` 字符大窗分块，无需配置任何外部 API Key。
  - **🔑 外部 OpenAI-Compatible / DeepSeek API（`provider = "external"`）**：零宿主额度消耗，34 KB 并发 Map 分块 + 推理模型全局 Later-Wins 冲突仲裁（带平滑回退）。
- **可视化 MCP App 设置面板（`/handoff config`）**：通过 `ui://session-handoff/settings.html` 一键切换引擎与模型，API Key 仅通过 `APP_ONLY` 工具写入 `${PLUGIN_DATA}/credentials.json`（`0600`），永不进入对话上下文。
- **v0.2.2 真机痛点加固**：
  - **显式置顶移交（`--transfer-pin`）**：默认死守安全锁 ③（`pinned`/`starred` 绝不删）；仅在同时显式传入 `--spawn-next --transfer-pin` 时，先通过原生 UTF-8 JSON 给新会话置顶并保留中文标题，失败则 fail-closed 中止，成功后仅解除非 `starred` 的旧置顶会话。
  - **600 秒长时合压超时**：`mcp_config.json` 显式配置 `"timeoutSeconds": 600`，适配 900 KB+ 多代超长会话合压。
  - **`*_stats.json` 自动落盘**：每次 `handoff_prepare` 与内联蒸馏自动伴随写出 `*_stats.json` 审计账本（耗时、调用数、Token、引擎、输入/输出字节）。
- **同仓双端 Monorepo**：根目录为 Antigravity 插件，`packages/dsh-session-handoff/` 提供纯 TypeScript 的 DeepSeek Harness (`dsh`) / Cordis 适配包。
- 完整中文文档见 [README.zh-CN.md](./README.zh-CN.md)，脱敏基准评测与本地自测见 [docs/BENCHMARK.md](./docs/BENCHMARK.md)。

</details>

---

## Why Session Handoff?

Long-running engineering conversations degrade over time: stale architecture proposals linger in context, tool dumps bloat token usage, and rotating to a new session risks losing unfixed bugs or exact `file#L` anchors.

**Session Handoff** solves this with a deterministic **4-stage Route B distillation pipeline** paired with **4-layer deletion safety locks**:

1. **Stage 1 — Deterministic Preprocessing**: Strips harness/system noise (`<ADDITIONAL_METADATA>`, `<SYSTEM_MESSAGE>`), deduplicates repeated prompt blocks, trims oversized tool logs, extracts an **Atomic Fact Ledger** (paths, ports, env vars, commits, thresholds), and isolates the latest turns in a **verbatim Tail Pass-Through Zone**.
2. **Stage 2 — Map (Large-Window / Concurrent)**: Extracts structured chronological fact cards across ordered history chunks.
3. **Stage 3 — Global Later-Wins Conflict Arbitration (Reduce)**: Resolves multi-session reversals chronologically (e.g., `PostgreSQL -> DuckDB -> SQLite WAL`), preserving rejected candidates' hard limits while ensuring only the latest active decision wins.
4. **Stage 4 — Code-Level Provenance Verification & Byte Budget Guard**: Verifies that every critical tail entity (`file#L`, ports, commit SHAs) survives in `HANDOFF.md`, supplements missing items automatically, and enforces a strict UTF-8 byte ceiling (`<= 15,360` bytes by default).

---

## What's New in `v0.2.2`

- **Explicit Pin Transfer (`--transfer-pin`)**: Safety Lock ③ still protects `pinned` and `starred` conversations by default. When explicitly combined with `--spawn-next`, the Python `ConversationClient` (native UTF-8 JSON) pins the newly created successor first while preserving CJK/emoji titles; if pinning fails, execution aborts fail-closed without touching any old session. Only non-starred `pinned` old sessions are unpinned right before Lock ② cleanup (`starred` sessions remain strictly untouchable).
- **600s MCP Timeout (`timeoutSeconds: 600`)**: Configured in `mcp_config.json` to prevent premature 3-minute timeouts during 900 KB+ multi-generation distillations.
- **Automatic Companion `*_stats.json` Telemetry**: Both `handoff_prepare` (MCP) and `lifecycle.py` automatically persist `*_stats.json` alongside every generated `HANDOFF.md` (`elapsedSec`, `apiCalls`, `promptTokens`, `completionTokens`, `provider`, `inputBytes`, `outputBytes`) for offline auditing even if a UI client disconnects.
- **Dual-Platform Monorepo (`packages/dsh-session-handoff`)**: Ships a pure TypeScript Cordis / DeepSeek Harness (`dsh`) adapter package alongside the root Antigravity plugin with zero interference.

---

## Quick Start (Antigravity Plugin)

### 1. Visual Configuration (`/handoff config`)
Invoke `/handoff config` (or open **Session Handoff** from the side-pane `+` menu / sidebar) to:
- Use **Antigravity Native Quota (`provider = "antigravity"`, default)** with zero API keys, or
- Switch to **External OpenAI-Compatible / DeepSeek API (`provider = "external"`)** and store your API key privately in `${PLUGIN_DATA}/credentials.json` (`0600`) via `APP_ONLY` MCP tools.

### 2. Slash Command & MCP Tools
- `handoff_status` — Inspect effective non-secret settings, `agy` CLI readiness, and masked key status.
- `handoff_prepare` — Fail-closed export + verify + distill ordered `conversation_ids` into `HANDOFF.md` and companion `*_stats.json`.
- `handoff_configure` — Update non-secret preferences (`provider`, `agy_model`, `agy_effort`, `base_url`, `map_model`, `reduce_model`, `export_dir`).
- `handoff_open_settings` — Launch the visual MCP App settings panel.

### 3. CLI Usage

```bash
# Run the stdio MCP server
uv run --project . session-handoff mcp

# Offline file distillation (chronological order: oldest -> newest)
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --max-bytes 15360 \
  --stats-json HANDOFF_stats.json

# Full lifecycle rotation with dry-run preview
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --next-title "Session Gen-3 · Architecture Follow-up" \
  --transfer-pin \
  --cleanup delete \
  --dry-run
```

> **Windows PowerShell 5.1 Note**: Never hand-craft `Invoke-RestMethod` calls with CJK `-Body` payloads to `UpdateConversation` in PowerShell 5.1 — its default ANSI/ASCII encoding turns Chinese titles into `????`. Always use `session-handoff run --transfer-pin`, which sends native UTF-8 JSON via Python `ConversationClient`.

---

## 4-Layer Deletion Safety Locks

| Lock | Guarantee |
| :--- | :--- |
| **① Fail-Closed Backup** | Every target conversation must export and pass non-empty turn verification before any delete/archive RPC. |
| **② Run-State Guard & `reap-self`** | Non-self sessions must be `RUN_STATE_IDLE`. Active self-retirement requires `--retire-self --spawn-next`, spawning a detached background reaper that waits for `RUN_STATE_IDLE`. |
| **③ Pinned / Starred Protection** | `pinned` and `starred` sessions are never deleted by default. `--transfer-pin` (requires `--spawn-next`) pins the successor first (fail-closed) and only unpins non-starred `pinned` sessions. |
| **④ Spawn-Before-Delete & `--dry-run`** | Successor creation must return a valid `conversation.id` before any cleanup. `--dry-run` guarantees 0 write/update/delete RPCs. |

---

## Monorepo Layout

```text
session-handoff/
├── plugin.json                     # Antigravity plugin manifest (v0.2.2)
├── mcp_config.json                 # MCP stdio server config (timeoutSeconds: 600)
├── skills/handoff/SKILL.md         # /handoff agent workflow & safety rules
├── src/session_handoff/            # Python Route B pipeline, CLI, MCP server & UI
├── tests/                          # Pytest suite + synthetic conflict-reversal fixtures
├── docs/BENCHMARK.md               # Sanitized benchmarks & reproducible self-test suite
└── packages/
    └── dsh-session-handoff/        # Pure TypeScript DeepSeek Harness (dsh) / Cordis plugin
```

For DeepSeek Harness (`dsh`) installation and `cordis.patch.yml` setup, see [packages/dsh-session-handoff/README.md](./packages/dsh-session-handoff/README.md).

---

## Benchmarks & Verification

See [docs/BENCHMARK.md](./docs/BENCHMARK.md) for sanitized compression ratios, dual-engine latency comparisons, and the reproducible multi-generation conflict-reversal test suite.

```bash
# Python unit & synthetic benchmark tests
uv sync --group dev
uv run --project . pytest -q

# Antigravity strict plugin validation
agy plugin validate . --strict

# DeepSeek Harness (dsh) TypeScript adapter verification
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## License

[MIT](./LICENSE)
