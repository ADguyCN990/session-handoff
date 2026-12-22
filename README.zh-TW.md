# Session Handoff (`v0.2.2`)

<p align="center">
  <a href="./README.md">English</a> ·
  <a href="./README.zh-CN.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="./README.ja.md">日本語</a> ·
  <a href="./README.ko.md">한국어</a>
</p>

> 將超長多代 AI 對話蒸餾為精簡、無衝突的 `HANDOFF.md`（`<= 15 KB`），執行 fail-closed 原始紀錄備份，並安全輪換至全新續接工作階段——**開箱零設定**，同時支援 **Antigravity** 與 **DeepSeek Harness (`dsh`)**。

---

## 核心特色

- **開箱即用雙蒸餾引擎**：
  - **⚡ Antigravity 原生額度（`provider = "antigravity"`，預設）**：透過官方 `agy` CLI 的 UTF-8 `stdin` 管線執行（避開 Windows 32 KB `argv` 上限），支援 `<= 240,000` 清洗字元單次全域仲裁與超長語料大窗分塊，無需設定外部 API Key。
  - **🔑 外部 OpenAI-Compatible / DeepSeek API（`provider = "external"`）**：零宿主額度消耗，採用 34 KB 並發 Map 分塊 + 推理模型全域 Later-Wins 衝突仲裁（附平滑回退機制）。
- **視覺化 MCP App 設定面板（`/handoff config`）**：透過 `ui://session-handoff/settings.html` 一鍵切換引擎與模型，API Key 僅經由 `APP_ONLY` 工具寫入 `${PLUGIN_DATA}/credentials.json`（`0600`），絕不進入對話上下文。
- **四階段 Route B 蒸餾管線 + 四層刪除安全鎖**：確定性雜訊過濾、原子事實帳本、尾部無損透傳區、程式碼級溯源補全與 UTF-8 位元組上限守衛（預設 `<= 15,360` bytes）。

---

## `v0.2.2` 更新重點

1. **顯式置頂移交（`--transfer-pin`）**：
   - 預設維持安全鎖 ③（`pinned` / `starred` 絕對不刪）。
   - 僅在同時顯式傳入 `--spawn-next --transfer-pin` 時，透過 Python `ConversationClient`（原生 UTF-8 JSON）先置頂新工作階段並完整保留中文標題；若新工作階段置頂失敗立即 fail-closed 中止，且永不解除 `starred: true` 的保護。
   - **Windows PowerShell 5.1 提醒**：切勿以 `Invoke-RestMethod` 手寫含中文 `-Body` 的 `UpdateConversation` 請求（會將中文標題毀損為 `????`），請統一使用 `session-handoff run --transfer-pin`。
2. **600 秒長時合壓逾時**：`mcp_config.json` 設定 `"timeoutSeconds": 600`，避免 900 KB+ 多代合壓誤報逾時。
3. **蒸餾統計 `*_stats.json` 自動落盤**：`handoff_prepare` 與 `lifecycle.py` 自動伴隨寫出 `*_stats.json`（記錄 `elapsedSec`、`apiCalls`、`promptTokens`、`completionTokens`、`provider`、`inputBytes`、`outputBytes`）。
4. **同倉 Monorepo（`packages/dsh-session-handoff`）**：提供純 TypeScript 的 DeepSeek Harness (`dsh`) / Cordis 轉接套件。

---

## 快速開始

```bash
# 啟動 MCP stdio 伺服器
uv run --project . session-handoff mcp

# 離線檔案蒸餾（依時間順序：舊 -> 新）
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --max-bytes 15360 \
  --stats-json HANDOFF_stats.json

# 完整生命週期輪換（搭配 --dry-run 預檢）
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --next-title "第三代續接 · 架構收尾" \
  --transfer-pin \
  --cleanup delete \
  --dry-run
```

---

## 基準評測與驗證

- 去識別化基準與合成衝突反轉自測：[docs/BENCHMARK.md](./docs/BENCHMARK.md)
- DeepSeek Harness (`dsh`) 端說明：[packages/dsh-session-handoff/README.md](./packages/dsh-session-handoff/README.md)

```bash
uv sync --group dev
uv run --project . pytest -q
agy plugin validate . --strict
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## 授權條款

[MIT](./LICENSE)
