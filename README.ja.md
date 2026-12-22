# Session Handoff (`v0.2.3`)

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

## `v0.2.3` の主な変更点

1. **Antigravity 4 段階ゼロデッドエンドルーティング（`agy` CLI 未導入でも動作）**：`find_agy_cli()` で標準パスを統一探索。`agy` 不在＋外部キー有りの場合は `external` へ自動フォールバック、両方不在の場合は `mode: "host_distill_required"` + 純コード検証ツール `handoff_finalize`（`provider: "host_subagent"`）で完結。
2. **`dsh` ネイティブ `ctx.llm` 再利用 + 4 値自動ルーティング**：`packages/dsh-session-handoff` が `dsh.bundle.patch: "./cordis.patch.yml"` に準拠し、`auto | dsh | external | antigravity` に対応（`dsh` モードは Python 不要の純 TypeScript で完結）。
3. **`v0.2.2` からの継続強化**：明示的ピン引き継ぎ `--transfer-pin`、600 秒 MCP タイムアウト、`*_stats.json` 自動保存。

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
