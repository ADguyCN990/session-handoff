# Session Handoff (`v0.2.2`)

<p align="center">
  <a href="./README.md">English</a> ·
  <a href="./README.zh-CN.md">简体中文</a> ·
  <a href="./README.zh-TW.md">繁體中文</a> ·
  <strong>日本語</strong> ·
  <a href="./README.ko.md">한국어</a>
</p>

> 長期にわたる複数セッションの AI 会話を、矛盾のないコンパクトな `HANDOFF.md`（`<= 15 KB`）へ蒸留し、fail-closed な原本バックアップと安全な後継セッションへの引き継ぎを実現します。**Antigravity** と **DeepSeek Harness (`dsh`)** の両方にゼロ設定で対応。

---

## 主な特徴

- **ゼロ設定デュアル蒸留エンジン**：
  - **⚡ Antigravity ネイティブクォータ（`provider = "antigravity"`・デフォルト）**：公式 `agy` CLI へ UTF-8 `stdin` パイプ経由で送信（Windows の 32 KB `argv` 制限を回避）。`<= 240,000` 文字までは単一パスで全体調停し、大規模コーパスは自動で `~120,000` 文字単位に分割。外部 API キー不要。
  - **🔑 外部 OpenAI-Compatible / DeepSeek API（`provider = "external"`）**：ホスト側クォータ消費ゼロ。34 KB 並列 Map チャンク + 推論モデルによる Later-Wins 衝突調停（フォールバック内蔵）。
- **ビジュアル MCP App 設定パネル（`/handoff config`）**：`ui://session-handoff/settings.html` からワンクリックでエンジン切替が可能。API キーは `APP_ONLY` ツール経由で `${PLUGIN_DATA}/credentials.json`（`0600`）へ保存され、LLM チャット文脈には一切露出しません。
- **4 段階 Route B パイプライン + 4 層削除安全ロック**：ノイズ除去・原子事実台帳・末尾ロスレス透過ゾーン・コードレベル検証および UTF-8 バイト上限ガード（既定 `<= 15,360` バイト）。

---

## `v0.2.2` の主な変更点

1. **明示的ピン引き継ぎ（`--transfer-pin`）**：
   - 既定では安全ロック ③（`pinned` / `starred` の保護）を厳守します。
   - `--spawn-next --transfer-pin` を両方明示指定した場合のみ、Python `ConversationClient`（ネイティブ UTF-8 JSON）で後継セッションを先にピン留め（マルチバイト文字タイトルを保持）。ピン留めに失敗した場合は fail-closed で中断し、旧セッションの解除・削除は一切行いません。`starred: true` は常に絶対保護されます。
   - **Windows PowerShell 5.1 注意事項**：PowerShell 5.1 で日本語/中国語を含む `-Body` を `Invoke-RestMethod` で `UpdateConversation` へ手書き送信しないでください（既定エンコーディングで `????` に文字化けします）。必ず `session-handoff run --transfer-pin` を使用してください。
2. **MCP 長時間蒸留タイムアウト（`timeoutSeconds: 600`）**：`mcp_config.json` に 600 秒タイムアウトを設定し、900 KB+ 規模の多世代蒸留での誤タイムアウトを防止。
3. **統計ファイル `*_stats.json` の自動保存**：`handoff_prepare` と `lifecycle.py` が `HANDOFF.md` と同時に `*_stats.json`（`elapsedSec`, `apiCalls`, `promptTokens`, `completionTokens`, `provider`, `inputBytes`, `outputBytes`）を自動出力。
4. **Monorepo デュアル対応（`packages/dsh-session-handoff`）**：純 TypeScript の DeepSeek Harness (`dsh`) / Cordis アダプターを同梱。

---

## クイックスタート

```bash
# MCP stdio サーバー起動
uv run --project . session-handoff mcp

# オフライン蒸留（時系列順：古い -> 新しい）
uv run --project . session-handoff distill \
  --inputs session1.md session2.md \
  --output HANDOFF.md \
  --provider antigravity \
  --max-bytes 15360 \
  --stats-json HANDOFF_stats.json

# ライフサイクル実行（dry-run 事前確認）
uv run --project . session-handoff run \
  --conv-ids id1,id2 \
  --spawn-next \
  --next-title "第3世代引き継ぎ · アーキテクチャ整理" \
  --transfer-pin \
  --cleanup delete \
  --dry-run
```

---

## ベンチマークと検証

- 匿名化ベンチマークと合成衝突反転テスト：[docs/BENCHMARK.md](./docs/BENCHMARK.md)
- DeepSeek Harness (`dsh`) アダプター：[packages/dsh-session-handoff/README.md](./packages/dsh-session-handoff/README.md)

```bash
uv sync --group dev
uv run --project . pytest -q
agy plugin validate . --strict
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## ライセンス

[MIT](./LICENSE)
