# Session Handoff (Candidate B) 实现计划

> **面向 AI 代理的工作者：** 按任务顺序执行 TDD（红灯 -> 绿灯 -> 重构 -> Commit）。步骤使用复选框（`- [ ]`）跟踪进度。

**目标：** 在独立目录构建可直接开源与上架 Antigravity Marketplace 的全局插件 `session-handoff`（Candidate B），提供 `/handoff` 斜杠命令、原生凭证注入 MCP 服务、Route B 四阶段蒸馏引擎、统一 CLI 及 4 重会话清理安全锁。

**架构：** 分为 6 个低耦合子模块：（1）插件包元信息与非阻塞 `SessionStart` 自动更新钩子；（2）持久化配置与密钥隔离层 `settings.py`；（3）SQLite Protobuf + `transcript_full.jsonl` 双源导出与非空校验器 `exporter.py`；（4）Route B 四阶段蒸馏流水线 `distill/`（Stage 1 确定性降噪/原子索引/末轮直通 + Stage 2 `pydantic-ai-slim[openai]` 并发 Map + Stage 3 `deepseek-reasoner` 冲突仲裁 Reduce + Stage 4 Provenance 漏项补录与 UTF-8 字节守卫）；（5）Connect HTTP+JSON 客户端与 4 重安全锁生命周期管理 `lifecycle.py`；（6）纯净 stdio MCP 服务端 `mcp_server.py` 与统一 CLI `cli.py`。

**技术栈：** Python >= 3.11、`uv`、`pydantic-ai-slim[openai]`、`openai`、`pydantic`、`httpx`、`pytest`、`pytest-asyncio`。

**规格：** `docs/spec.md`

---

## 全局约束

- 所有产物严格写入 `C:\Users\admin\.gemini\handoff-arena\candidate-b` 并初始化独立 git 仓库。
- 100% 开源跨平台洁癖：源码、测试、文档中严禁出现私人项目名或本机绝对路径；一律使用 `Path.home()`、`os.environ["PLUGIN_ROOT"]`、`os.environ["PLUGIN_DATA"]`。
- 依赖精确锁定纯上游 `pydantic-ai-slim[openai]`（严禁安装全量 `pydantic-ai`）。
- DeepSeek 协议兼容铁律：Map 阶段使用 `PromptedOutput`（绝不发送 `json_schema` `response_format`），Reduce 阶段走纯文本/Markdown 输出（无 `json_schema`、无 forced `tool_choice`），支持平滑回退 `map_model`。
- `mcp_config.json` 中 `env` 仅映射 `HANDOFF_API_KEY`，严禁重复声明 `PLUGIN_ROOT` / `PLUGIN_DATA`。
- `hooks.json` 位于插件根目录，执行 `./scripts/auto_update.py` 并在 stdout 输出 `{}`。
- 最终必须 `uv run --project . pytest -q` 100% 离线全绿，且 `agy plugin validate . --strict` 退出码 0（0 errors, 0 warnings）。

## 审查重点（Review Focus）

1. **多字节中文 UTF-8 截断越界**：当 `HANDOFF.md` 包含大量中文字符且触发 `max_bytes` 守卫时，按字符粗切会损坏编码或超出字节上限 —— 必须在 Stage 4 测试中用纯中文长文断言 `len(out.encode("utf-8")) <= max_bytes` 且可完整 UTF-8 解码。
2. **Stage 2/3 异常响应与 Reasoner 不可用**：当自定义厂商不支持 `deepseek-reasoner`（返回 400/404）或 Map 某分片返回带 Markdown 围栏的 JSON 时，不应崩溃 —— 必须在流水线测试中断言自动回退 `map_model` 与稳健解析。
3. **MCP Stdio 协议 stdout 污染**：任何意外 `print()` 或第三方库日志写入 `stdout` 都会破坏 JSON-RPC 握手 —— 必须在真实子进程 MCP 集成测试中逐行 `json.loads()` 校验 stdout 100% 纯净。
4. **`--retire-self` 同步自杀与未建新删旧**：当 `--retire-self --cleanup delete` 在无 `--spawn-next` 或 `CreateConversation` 返回非 200 时被调用，必须 0 次调用 `DeleteConversation`；建新成功时必须在后台脱离进程 `reap-self` 等到 `RUN_STATE_IDLE` 后再删。
5. **非 UTF-8 / 空数据库 / 损坏 Protobuf 备份**：当目标会话 `.db` 和 `.jsonl` 均缺失或无有效轮次时，Lock ① 必须 Fail-Closed 非零中止且 0 次调用 `DeleteConversation`。

---

## 任务拆解

### 任务 1：项目脚手架、插件元数据与自动更新钩子
**文件：**
- 创建：`pyproject.toml`, `plugin.json`, `mcp_config.json`, `hooks.json`, `assets/logo.svg`, `scripts/auto_update.py`, `skills/handoff/SKILL.md`, `README.md`, `LICENSE`, `.gitignore`, `src/session_handoff/__init__.py`
- 测试：`tests/test_cli_and_hooks.py`（钩子节流与 stdout `{}` 协议测试）

- [ ] **步骤 1**：初始化 git 仓库，创建 `pyproject.toml`（锁定 `pydantic-ai-slim[openai]`、`openai`、`pydantic`、`httpx`，暴露 `session-handoff` 与 `agy-handoff`），执行 `uv sync` 验证依赖安装精简无误。
- [ ] **步骤 2**：编写 `tests/test_cli_and_hooks.py` 测试 `scripts/auto_update.py` 输出 `{}`、24h 节流落盘 `update_state.json` 及非阻塞快速退出；运行确认红灯。
- [ ] **步骤 3**：实现 `scripts/auto_update.py`、`plugin.json`、`mcp_config.json`、`hooks.json`、`assets/logo.svg`、`skills/handoff/SKILL.md`、`README.md`、`LICENSE`。
- [ ] **步骤 4**：运行 `uv run --project . pytest tests/test_cli_and_hooks.py -q` 与 `agy plugin validate . --strict` 验证 0 errors / 0 warnings，Commit。

### 任务 2：持久化配置与密钥隔离层（`settings.py`）
**文件：**
- 创建：`src/session_handoff/settings.py`
- 测试：`tests/test_settings.py`

- [ ] **步骤 1**：编写 `tests/test_settings.py`（覆盖默认值、`PLUGIN_DATA` 持久化、`Desktop` 不存在回退、`HANDOFF_API_KEY > DEEPSEEK_API_KEY > OPENAI_API_KEY` 优先级、`handoff_status()` 绝不泄露密钥明文）；运行确认红灯。
- [ ] **步骤 2**：实现 `src/session_handoff/settings.py`（`HandoffSettings`、`load_settings`、`save_settings`、`resolve_api_key`、`get_status`）。
- [ ] **步骤 3**：运行 `uv run --project . pytest tests/test_settings.py -q` 验证全绿，Commit。

### 任务 3：双源会话导出器与备份校验器（`exporter.py`）
**文件：**
- 创建：`src/session_handoff/exporter.py`
- 测试：`tests/test_exporter.py`

- [ ] **步骤 1**：编写 `tests/test_exporter.py`（合成 SQLite Protobuf `.db` 含 step_type 14/15、合成 `transcript_full.jsonl` 含 `<USER_REQUEST>` 与 `PLANNER_RESPONSE`、双源择多、空源抛 `ExportError`、`verify_backup` 校验空文件/无轮次失败）；运行确认红灯。
- [ ] **步骤 2**：实现 `src/session_handoff/exporter.py`（`decode_varint`、`parse_protobuf`、`extract_messages_from_db`、`extract_messages_from_jsonl`、`export_conversation`、`verify_backup`）。
- [ ] **步骤 3**：运行 `uv run --project . pytest tests/test_exporter.py -q` 验证全绿，Commit。

### 任务 4：Route B 蒸馏引擎 Stage 1（降噪 + 原子事实账本 + 末轮直通）
**文件：**
- 创建：`src/session_handoff/distill/__init__.py`, `src/session_handoff/distill/models.py`, `src/session_handoff/distill/stage1_preprocess.py`, `tests/fixtures/synthetic_sessions.py`
- 测试：`tests/test_distill_stage1.py`

- [ ] **步骤 1**：编写合成多轮架构对话 fixture `tests/fixtures/synthetic_sessions.py`（包含壳噪音、超长工具日志、重复粘贴段落、跨会话双重反转决策、用户否决 AI 提案、落选方案的第三方 API 硬阈值、已删除遗留文件、末轮新发现未修 Bug 精确 `file#L` 行号、端口与 Commit SHA）及 `tests/test_distill_stage1.py`；运行确认红灯。
- [ ] **步骤 2**：实现 `distill/models.py`（`AtomicFactIndex`、`DecisionRecord`、`ChunkFactCard`、`Stage1Result`、`DistillStats`）与 `distill/stage1_preprocess.py`（`preprocess_sessions`、`strip_noise`、`extract_atomic_facts`、`split_tail_passthrough`）。
- [ ] **步骤 3**：运行 `uv run --project . pytest tests/test_distill_stage1.py -q` 验证全绿，Commit。

### 任务 5：Route B 蒸馏引擎 Stage 2–4（并发 Map + Reasoner 仲裁 Reduce + Provenance 核验与字节守卫）
**文件：**
- 创建：`src/session_handoff/distill/stage2_map.py`, `src/session_handoff/distill/stage3_reduce.py`, `src/session_handoff/distill/stage4_provenance.py`, `src/session_handoff/distill/pipeline.py`
- 测试：`tests/test_distill_pipeline.py`

- [ ] **步骤 1**：编写 `tests/test_distill_pipeline.py`（使用离线 Fake/Mock LLM Client 测试：并发 Map `PromptedOutput` 聚合、Reasoner Later-Wins 冲突仲裁与「🚫 已推翻废案墓碑」保留、Reasoner 400/404 自动回退 `map_model`、Stage 4 Provenance 检出末轮遗漏实体并触发 1 次定向补录、中英文混合超长文本严格满足 `<= 15360` UTF-8 字节、`stats.json` 字段完整）；运行确认红灯。
- [ ] **步骤 2**：实现 `stage2_map.py`（基于 `pydantic-ai-slim[openai]` `Agent` + `PromptedOutput(ChunkFactCard)` + `asyncio.Semaphore(5)`）、`stage3_reduce.py`（`deepseek-reasoner` 纯文本推理 + 回退）、`stage4_provenance.py`（末轮实体覆盖核验 + 1 次定向补录 + 确定性兜底 + 分段字节压缩与 UTF-8 硬守卫）、`pipeline.py`（四阶段编排与 `DistillStats` 计算）。
- [ ] **步骤 3**：运行 `uv run --project . pytest tests/test_distill_pipeline.py -q` 验证全绿，Commit。

### 任务 6：Connect 客户端与 4 重会话清理安全锁（`conversations_client.py` + `lifecycle.py`）
**文件：**
- 创建：`src/session_handoff/conversations_client.py`, `src/session_handoff/lifecycle.py`
- 测试：`tests/test_lifecycle_locks.py`

- [ ] **步骤 1**：编写 `tests/test_lifecycle_locks.py`（启动真实本地随机端口 HTTP Mock `ConversationService`，逐项验证 5 项安全锁测试：① 备份失败 Fail-Closed 0 次 `DeleteConversation`；② 非自身 `RUN_STATE_RUNNING` / `CANCELLING` 拒删；③ `pinned`/`starred` 绝对不删不归档；④ `CreateConversation` 失败或无 ID 时 0 次删旧 + `--dry-run` 0 次写/删；⑤ `--retire-self` 不在 `RUNNING` 时同步自杀，派生 `reap-self` 等到变为 `RUN_STATE_IDLE` 后再删）；运行确认红灯。
- [ ] **步骤 2**：实现 `conversations_client.py` 与 `lifecycle.py`（含 `run_lifecycle` 与 `run_reap_self`）。
- [ ] **步骤 3**：运行 `uv run --project . pytest tests/test_lifecycle_locks.py -q` 验证全绿，Commit。

### 任务 7：MCP Stdio 服务端（`mcp_server.py`）与统一 CLI（`cli.py`）
**文件：**
- 创建：`src/session_handoff/mcp_server.py`, `src/session_handoff/cli.py`
- 测试：`tests/test_mcp_server.py`, 扩展 `tests/test_cli_and_hooks.py`

- [ ] **步骤 1**：编写 `tests/test_mcp_server.py`（通过真实子进程启动 `session-handoff mcp`，执行 `initialize` / `tools/list` / `tools/call` 调用 `handoff_status`、`handoff_configure`、`handoff_prepare` 并校验 stdout 逐行合法 JSON-RPC 纯净度）及 CLI `distill` / `run` / `lifecycle` / `agy-handoff` 测试；运行确认红灯。
- [ ] **步骤 2**：实现 `mcp_server.py` 与 `cli.py`。
- [ ] **步骤 3**：运行全量 `uv run --project . pytest -q` 验证全部通过，Commit。

### 任务 8：插件严格校验、独立代码审查与最终验收
- [ ] **步骤 1**：运行 `agy plugin validate . --strict` 确认退出码 0（0 errors, 0 warnings），执行开源洁癖扫描确认 0 私人项目名与 0 硬编码路径。
- [ ] **步骤 2**：派发独立代码审查子代理按 `requesting-code-review` 审查全量实现，修复所有 Critical / Important 问题。
- [ ] **步骤 3**：再次完整运行 `uv run --project . pytest -q` 与 `agy plugin validate . --strict` 取得新鲜验收证据后输出最终交付报告。
