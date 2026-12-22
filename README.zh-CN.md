# Session Handoff (`v0.2.2`)

<p align="center">
  <a href="./README.md">English</a> ·
  <strong>简体中文</strong> ·
  <a href="./README.zh-TW.md">繁體中文</a> ·
  <a href="./README.ja.md">日本語</a> ·
  <a href="./README.ko.md">한국어</a>
</p>

> 将超长多代 AI 对话蒸馏为紧凑、无冲突的 `HANDOFF.md`（`<= 15 KB`），执行 fail-closed 原始记录备份，并安全轮换到全新的续接会话——**开箱零配置**，同时支持 **Antigravity** 与 **DeepSeek Harness (`dsh`)**。

---

## 核心特性

- **开箱即用双蒸馏引擎**：
  - **⚡ Antigravity 原生额度（`provider = "antigravity"`，默认）**：通过官方 `agy` CLI 的 UTF-8 `stdin` 管道运行（彻底规避 Windows 32 KB `argv` 限制），支持 `<= 240,000` 清洗字符单次长窗全局仲裁，超长语料自动切换 `~120,000` 字符大窗分块，无需任何外部 API Key。
  - **🔑 外部 OpenAI-Compatible / DeepSeek API（`provider = "external"`）**：零宿主额度消耗，采用 34 KB 并发 Map 分块（`pydantic-ai-slim[openai]`）+ 推理模型全局 Later-Wins 冲突仲裁（内置平滑回退）。
- **官方 MCP App 可视化设置面板（`/handoff config`）**：
  - 通过 `ui://session-handoff/settings.html` 单文件自包含界面提供，支持从 `/handoff config`、侧栏 `+` 菜单及左侧导航栏打开。
  - API Key 仅通过 `APP_ONLY` 工具（`visibility: ["app"]`）写入 `${PLUGIN_DATA}/credentials.json`（`0600`），永不进入模型对话上下文。
- **四阶段 Route B 蒸馏流水线**：
  1. **Stage 1（确定性预处理）**：剥离 `<ADDITIONAL_METADATA>` / `<SYSTEM_MESSAGE>` 系统噪声、去重重复大段、截断超大日志、抽取**原子事实账本**（文件路径、端口、环境变量、Commit SHA、硬阈值），并将最新轮次完整保留在**尾部无损透传区**。
  2. **Stage 2（Map 抽取）**：按时间顺序并发抽取结构化事实卡片。
  3. **Stage 3（全局 Later-Wins 冲突仲裁）**：按时间线裁决多代方案反转（如 `PostgreSQL -> DuckDB -> SQLite WAL`），保留废弃方案的硬阈值教训，同时确保仅最新定案生效。
  4. **Stage 4（代码级溯源校验与字节上限守卫）**：校验尾部关键实体是否完整保留，缺失时自动补全，并严格守住 UTF-8 字节上限（默认 `<= 15,360` 字节）。

---

## `v0.2.2` 新增与加固

1. **显式置顶移交（`--transfer-pin`）**：
   - 默认仍严格执行安全锁 ③（`pinned: true` / `starred: true` 绝不删、记入 `skipped_protected`）。
   - 仅当 CLI (`run`/`lifecycle`) 同时显式传入 `--spawn-next --transfer-pin` 时：
     - 由 Python `ConversationClient`（原生 UTF-8 JSON）自动给新会话设置 `pinned: true` 并完整保留中文/Emoji 标题；
     - 若新会话置顶失败，立即 **fail-closed 中止**，绝不解除任何旧会话置顶或执行删除；
     - 仅对非 `starred` 的旧 `pinned` 会话在通过安全锁 ②（`RUN_STATE_IDLE` / `reap-self`）前解除置顶；`starred: true` 始终绝对受保护。
   - **Windows PowerShell 5.1 提示**：严禁在 PowerShell 5.1 中用 `Invoke-RestMethod` 手写带中文 `-Body` 的 `UpdateConversation` 请求（默认 ANSI/ASCII 编码会将中文标题覆写成 `????`），请始终使用 `session-handoff run --transfer-pin`。
2. **MCP 长时合压超时配置（`timeoutSeconds: 600`）**：
   - `mcp_config.json` 为 `handoff` 服务显式配置 `"timeoutSeconds": 600`，适配 900 KB+ 多代超长合压，避免 3 分钟误报超时。
3. **蒸馏统计 `*_stats.json` 自动落盘**：
   - `handoff_prepare`（MCP）与 `lifecycle.py` 每次调用 `distill_files()` 时自动伴随写出 `*_stats.json`（含 `elapsedSec`、`apiCalls`、`promptTokens`、`completionTokens`、`provider`、`inputBytes`、`outputBytes`），即使前端超时也能离线精确查账。
4. **同仓 Monorepo（`packages/dsh-session-handoff`）**：
   - 提供纯 TypeScript 的 DeepSeek Harness (`dsh`) / Cordis 插件适配包，与根目录 Antigravity 插件互不干扰。

---

## 快速上手

```bash
# 启动 MCP stdio 服务
uv run --project . session-handoff mcp

# 离线文件蒸馏（按时间先后顺序：旧 -> 新）
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --max-bytes 15360 \
  --stats-json HANDOFF_stats.json

# 完整生命周期轮换（先 dry-run 预检）
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --next-title "第三代续接 · 架构收尾" \
  --transfer-pin \
  --cleanup delete \
  --dry-run
```

---

## 四层删除安全锁

| 安全锁 | 保障机制 |
| :--- | :--- |
| **① Fail-Closed 备份验证** | 所有目标会话必须先导出并验证为非空有效 Markdown 备份，否则零删除。 |
| **② 运行态门禁与 `reap-self`** | 非当前会话必须处于 `RUN_STATE_IDLE`；退场当前会话需 `--retire-self --spawn-next`，由后台独立 `reap-self` 进程等待空闲后再安全清理。 |
| **③ 置顶与星标保护** | 默认绝不删 `pinned`/`starred`；显式 `--transfer-pin --spawn-next` 先置顶新会话（失败即中止），且永不碰 `starred`。 |
| **④ 先建后删与 `--dry-run`** | 新会话创建成功返回有效 ID 后才允许清理；`--dry-run` 严格保证 0 写/删 RPC。 |

---

## 基准评测、双端适配与验证

- 脱敏基准报告与公开合成冲突反转一键自测：[docs/BENCHMARK.md](./docs/BENCHMARK.md)
- DeepSeek Harness (`dsh`) 端安装与 `cordis.patch.yml` 配置：[packages/dsh-session-handoff/README.md](./packages/dsh-session-handoff/README.md)

```bash
# Python 单测与合成基准自测
uv sync --group dev
uv run --project . pytest -q

# Antigravity 插件严格校验
agy plugin validate . --strict

# dsh 端 TypeScript 类型检查与构建验证
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## 开源协议

[MIT](./LICENSE)
