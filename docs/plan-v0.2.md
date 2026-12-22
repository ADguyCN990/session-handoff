# Session Handoff v0.2.0 实现计划

> **面向 AI 代理的工作者：** 按任务顺序执行 TDD（红灯 -> 绿灯 -> 重构 -> Commit）。

**目标：** 将全局插件 `session-handoff` 升级至 `v0.2.0`：移除 `mcp_config.json` 强制变量弹窗实现开箱即用，新增官方 `agy` `stdin` 管道原生额度引擎（`provider="antigravity"`），调优外部 API 引擎与通用 Reduce 提示词，隔离私密凭证保险箱 `credentials.json`，并交付官方 `@modelcontextprotocol/ext-apps` 单文件可视化设置面板 `ui://session-handoff/settings.html`。

**架构：** 增量演进 5 个模块：（1）`settings.py` 扩展 `provider`/`agy_model`/`agy_effort` 与 `credentials.json`（0600 权限 + 掩码 + 环境变量优先级）；（2）新增 `distill/agy_provider.py` 实现官方 `agy` `stdin` 无头调用与 240K 单通 / 120K 大窗口分片路由；（3）更新 `distill/stage3_reduce.py` 与 `distill/pipeline.py` 统一双引擎编排、34K 外部 Map 分片及强化版 Reduce 提示词；（4）用系统临时目录 `esbuild` + `@modelcontextprotocol/ext-apps` 打包单文件 `src/session_handoff/ui/settings.html`；（5）升级 `mcp_server.py`、`cli.py`、`plugin.json`、`mcp_config.json`、`skills/handoff/SKILL.md` 与 `README.md`。

**技术栈：** Python >= 3.11、`uv`、`pydantic-ai-slim[openai]`、`httpx`、Node.js + `esbuild` + `@modelcontextprotocol/ext-apps`（仅用于临时目录离线打包）、`pytest`。

**规格：** `docs/spec-v0.2-dual-provider-and-ui.md`

---

## 全局约束
- 仅修改全局插件根目录，严禁触碰业务仓。
- 插件根目录绝不残留 `node_modules/`、`package.json` 等临时前端产物。
- 100% 开源洁癖：0 私人项目名、0 硬编码本机路径。
- 官方 `agy` 引擎只能通过 `stdin` 管道传参（避免 Windows 32KB `argv` 上限），绝不引入反代或 `*2api`。
- 最终必须 `uv run --project . pytest -q` 全绿，且 `agy plugin validate <plugin_dir> --strict` 0 errors / 0 warnings。

## 审查重点（Review Focus）
1. **Windows 32KB `argv` 上限**：`agy_provider.py` 必须把长提示词写入 `stdin`，`argv` 中绝不携带对话正文 —— 单测断言 `create_subprocess_exec` 的 `args` 不含提示词且 `communicate(input=...)` 收到完整 UTF-8 字节。
2. **API Key 零泄露**：`credentials.json` 存取、`handoff_status`、`handoff_open_settings`、`handoff_app_save_config`、`handoff_app_test_provider`（含失败异常分支）均不可回显明文 Key —— 单测断言整个序列化结果不含明文 Key。
3. **`APP_ONLY` 可见性隔离**：`handoff_app_save_config` 与 `handoff_app_test_provider` 必须携带 `_meta: {"ui": {"visibility": ["app"]}}` —— 单测断言 `tools/list` 元数据精确匹配。
4. **单通 vs 大窗口分片切换**：`antigravity` 模式下 `<= 240,000` 字符走 1 次全局仲裁，`> 240,000` 字符走 `~120,000` 字符分片 Map + Reduce —— 单测用自定义阈值验证两条路径。
5. **`agy plugin validate --strict` 0 警告**：移除 `mcp_config.json` `variables` 后且打包单文件 `settings.html` 后，确保无未识别文件或 manifest 警告。

---

## 任务拆解

### 任务 1：配置扩展与 `credentials.json` 私密保险箱（`settings.py`）
- **文件**：修改 `src/session_handoff/settings.py`、`tests/test_settings.py`
- [ ] **步骤 1**：在 `tests/test_settings.py` 新增 `provider`/`agy_model`/`agy_effort` 默认值与持久化测试、`credentials.json` 保存/读取/清除/优先级测试、`mask_api_key` 与零明文泄露测试；运行确认红灯。
- [ ] **步骤 2**：实现 `settings.py` 扩展字段、`save_credentials`、`clear_credentials`、`load_vault_api_key`、`mask_api_key`、`check_agy_cli` 与增强版 `get_status()`。
- [ ] **步骤 3**：运行 `pytest tests/test_settings.py -q` 验证全绿，Commit。

### 任务 2：官方 `agy` 原生额度引擎与双引擎蒸馏编排（`agy_provider.py`、`stage3_reduce.py`、`pipeline.py`）
- **文件**：创建 `src/session_handoff/distill/agy_provider.py`、`tests/test_agy_provider.py`；修改 `src/session_handoff/distill/models.py`、`src/session_handoff/distill/stage3_reduce.py`、`src/session_handoff/distill/pipeline.py`、`scripts/auto_update.py`
- [ ] **步骤 1**：编写 `tests/test_agy_provider.py`（100% Mock 子进程，验证 `stdin` 管道传参、无 `--print` 吞参、可选 `--model`/`--effort`、`<= 240K` 单通 1 次调用、`> 240K` 大窗口 Map+Reduce、Stage-4 Provenance 补录、34K 外部 Map 分片默认值与增强 Reduce 提示词关键词）；运行确认红灯。
- [ ] **步骤 2**：实现 `agy_provider.py`、更新 `models.py`（`DistillStats.provider`）、`stage3_reduce.py`（强化通用 Reduce 提示词）、`pipeline.py`（双引擎分发与 `chunk_target_chars = 34_000`）、`scripts/auto_update.py`（检测 `SESSION_HANDOFF_DISTILL_SUBPROCESS=1` 立即返回 `{}`）。
- [ ] **步骤 3**：运行 `pytest tests/test_agy_provider.py tests/test_distill_pipeline.py tests/test_distill_stage1.py -q` 验证全绿，Commit。

### 任务 3：打包官方 `@modelcontextprotocol/ext-apps` 单文件设置面板（`src/session_handoff/ui/settings.html`）
- **文件**：创建 `src/session_handoff/ui/settings.html`
- [ ] **步骤 1**：在系统临时目录安装 `@modelcontextprotocol/ext-apps` 与 `esbuild`，编写设置面板前端源码并打包为单一自包含 HTML 输出到 `src/session_handoff/ui/settings.html`（清理临时目录，插件目录零 `node_modules`/`package.json`）。
- [ ] **步骤 2**：校验 `settings.html` 包含 `<!DOCTYPE html>`、内联 SDK bundle、暗/亮主题变量回退、`handoff_app_save_config` 与 `handoff_app_test_provider` 调用。

### 任务 4：MCP App 协议升级、CLI 双引擎参数与插件包 v0.2.0 升级
- **文件**：修改 `src/session_handoff/mcp_server.py`、`src/session_handoff/cli.py`、`plugin.json`、`mcp_config.json`、`skills/handoff/SKILL.md`、`README.md`、`pyproject.toml`、`src/session_handoff/__init__.py`、`tests/test_mcp_server.py`、`tests/test_cli_and_hooks.py`
- [ ] **步骤 1**：扩展 `tests/test_mcp_server.py`（覆盖 `initialize` 声明 `resources`、`resources/list`、`resources/read` 返回 `text/html;profile=mcp-app`、`handoff_open_settings` 空参 `{}` 与 `aux_pane`/`global` `_meta`、`APP_ONLY` 工具 `visibility: ["app"]`、`handoff_app_save_config` 写 `credentials.json` 且零明文回显、`handoff_app_test_provider` 双模式测试）及 `tests/test_cli_and_hooks.py`（`--provider` 与 `--agy-model` 解析）；运行确认红灯。
- [ ] **步骤 2**：实现 `mcp_server.py`、`cli.py`、`plugin.json`、`mcp_config.json`、`skills/handoff/SKILL.md`、`README.md`、`pyproject.toml`、`__init__.py`。
- [ ] **步骤 3**：运行全量 `uv run --project . pytest -q` 验证全部绿灯，Commit。

### 任务 5：严格校验、独立代码审查、热重载与最终验证
- [ ] **步骤 1**：运行 `agy plugin validate . --strict` 验证 0 errors / 0 warnings，并做开源洁癖扫描。
- [ ] **步骤 2**：派发独立代码审查子代理审查 v0.2.0 全量改动，修复所有 Critical / Important 问题。
- [ ] **步骤 3**：重跑全量 `pytest -q` 与 `agy plugin validate --strict`，按需调用 `RefreshMcpServers` 热重载 `session-handoff_handoff`，提交干净的 `v0.2.0` commit 并同步备份至 `candidate-b`。
