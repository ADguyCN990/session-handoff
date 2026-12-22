# Session Handoff (`v0.2.3`)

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

## `v0.2.3` 零死角体验升级

1. **Antigravity 端 4 级零死角路由（无 `agy` CLI 也能零配置跑通）**：
   - **L0（`find_agy_cli()` 统一收口）**：按序探测 `AGY_CLI_PATH`、`PATH` 与官方默认安装目录（Windows `%LOCALAPPDATA%\agy\bin\agy.exe`、`%USERPROFILE%\.agy\bin\agy.exe`；macOS/Linux `~/.local/bin/agy`、`/opt/homebrew/bin/agy`、`/usr/local/bin/agy`），消除 PATH 假阴性。
   - **L1/L2（智能平滑降级）**：自动路由下若未安装 `agy` 但检测到外部 API Key，自动平滑降级到 `external` 并记录 `fallbackReason: "agy_cli_not_found"`。
   - **L3（纯 GUI 零配置兜底 + `handoff_finalize`）**：既无 `agy` 又无外部 Key 时，`handoff_prepare` 完成安全锁 ① 备份 + Stage 1 预处理并返回 `mode: "host_distill_required"`；宿主模型或 `invoke_subagent` 读取 `distill_prompt.md` 生成草稿后调用纯代码工具 `handoff_finalize`（0 LLM / 0 网络）核验尾部实体、硬裁剪字节上限并落盘 `HANDOFF.md` 与 `*_stats.json`（`provider: "host_subagent"`）。
2. **`dsh` 端原生复用 `ctx.llm` + 四值自动路由**：
   - `packages/dsh-session-handoff` 对齐 `dsh.bundle.patch: "./cordis.patch.yml"`，声明 `inject = ["tools"]` 并通过 `ctx.get("llm")` 动态探测模型服务，升级为 `auto | dsh | external | antigravity` 四值路由（默认 `auto` 优先走 `ctx.llm.stream` 纯 TypeScript 零 Python 原生蒸馏，严格过滤 `reasoning-delta` 并在 `error`/`aborted` 时明确报错）。
3. **延续 `v0.2.2` 核心加固**：显式置顶移交 `--transfer-pin`、600 秒 MCP 超时（`timeoutSeconds: 600`）与伴随 `*_stats.json` 自动落盘。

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
