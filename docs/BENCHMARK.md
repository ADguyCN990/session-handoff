# Session Handoff — Sanitized Benchmark & Reproducible Self-Test Suite (`v0.2.3`)

> **Privacy Notice**: All metrics, corpora, session IDs, and timelines in this document are **100% synthetic or anonymized**. No real user transcripts, private domains, personal identifiers, or production credentials appear anywhere in this repository.

---

## 1. Evaluation Methodology

Session Handoff is evaluated along four orthogonal axes:

1. **Byte Compression & Budget Compliance**: Output `HANDOFF.md` MUST stay strictly within the configured UTF-8 byte ceiling (`<= 15,360` bytes by default), even when distilling multi-generation corpora exceeding 500 KB–900 KB.
2. **Later-Wins Multi-Generation Conflict Arbitration**: Across chronologically ordered sessions (`Gen-1 -> Gen-2 -> Gen-3`), the pipeline must:
   - Promote the latest active decision (e.g., `PostgreSQL -> DuckDB -> SQLite WAL`, port `127.0.0.1:18840 -> 127.0.0.1:19840`, `SQLITE_BUSY_TIMEOUT_MS=5000 -> 8000`),
   - Clearly mark superseded proposals and physically deleted legacy files (`src/aurora/legacy_pg_adapter.py`),
   - Retain hard operational thresholds discovered on rejected candidates (`VENDORX_MAX_RPM=120`, `VENDORX_MAX_PAYLOAD_KB=512`).
3. **Tail Provenance Recall**: Critical entities in the latest turns (`file#L` anchors, commit SHAs, active ports, unfixed bug descriptions) are extracted deterministically in Stage 1 and verified by code in Stage 4 (`find_missing_tail_entities`).
4. **End-to-End Latency & Cost Predictability**: Measured via automatically persisted companion `*_stats.json` files (`elapsedSec`, `apiCalls`, `promptTokens`, `completionTokens`, `provider`, `inputBytes`, `outputBytes`).

---

## 2. Sanitized Dual-Engine Reference Metrics

Representative results measured on synthetic multi-session engineering corpora (noise + oversized logs + multi-generation decision reversals):

| Corpus Scale (Raw Input) | Engine (`provider`) | Output Size (`HANDOFF.md`) | Compression Ratio | Typical API / CLI Calls | Typical Wall-Clock Latency | Tail Provenance Recall |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Small (3-Gen Synthetic, ~8 KB)** | `antigravity` (single-pass) | ~1.4 KB | ~17.5% | 1 | 6–14 s | 100% |
| **Small (3-Gen Synthetic, ~8 KB)** | `external` (Map + Reduce) | ~1.5 KB | ~18.8% | 2 | 8–18 s | 100% |
| **Medium (2-Gen Corpus, ~180 KB)** | `antigravity` (single-pass `<= 240K chars`) | ~11.8 KB | ~6.6% | 1–2 | 25–55 s | 100% |
| **Medium (2-Gen Corpus, ~180 KB)** | `external` (34 KB concurrent Map + Reasoner) | ~12.4 KB | ~6.9% | 5–6 | 35–75 s | 100% |
| **Large (Multi-Gen Corpus, ~920 KB)** | `antigravity` (`~120K` large-window Map + Reduce) | ~14.6 KB | ~1.6% | 5–7 | 140–280 s | 100% |
| **Large (Multi-Gen Corpus, ~920 KB)** | `external` (concurrent Map + Reasoner) | ~14.9 KB | ~1.6% | 16–22 | 120–240 s | 100% |

> **Zero-Dead-End Routing Telemetry (`v0.2.3`)**:  
> On 900 KB+ multi-generation corpora, `mcp_config.json` sets `"timeoutSeconds": 600` and automatically writes `*_stats.json` alongside every `HANDOFF.md`. When `agy` CLI is absent under auto routing, `*_stats.json` also records `fallbackReason: "agy_cli_not_found"` (for L2 `external` fallback) or `provider: "host_subagent"` (for L3 pure-GUI `handoff_finalize`), and `dsh` native runs record `provider: "dsh"`.

---

## 3. Public Synthetic Multi-Generation Conflict-Reversal Corpus

The public synthetic fixture lives in [`tests/fixtures/synthetic_sessions.py`](../tests/fixtures/synthetic_sessions.py) (`MULTI_GEN_CONFLICT_SESSIONS`) and encodes a 3-generation engineering timeline:

| Generation | Key Events & Injected Noise | Expected Arbitration Outcome |
| :--- | :--- | :--- |
| **Gen 1** (`gen1_storage_selection.md`) | `<ADDITIONAL_METADATA>` + `<SYSTEM_MESSAGE>` noise, 80-line oversized log dump, duplicated prompt block; proposes PostgreSQL -> user overrides to DuckDB; tests VendorX API (`VENDORX_MAX_RPM=120`, `VENDORX_MAX_PAYLOAD_KB=512`); deletes `src/aurora/legacy_pg_adapter.py`. | Strip noise & dedup; mark PostgreSQL superseded and `legacy_pg_adapter.py` deleted; preserve VendorX hard limits. |
| **Gen 2** (`gen2_concurrency_pivot.md`) | DuckDB write-lock crash -> pivots to SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`, `127.0.0.1:18840`, commit `9f8e7d6`); records shutdown race in `src/aurora/worker_pool.py#L214-L238`. | Mark DuckDB superseded; track SQLite WAL migration and Gen-2 bug. |
| **Gen 3** (`gen3_drain_and_port_migration.md`) | Fixes `worker_pool.py#L214-L238` (commit `c4d5e6f`); migrates port `127.0.0.1:18840 -> 127.0.0.1:19840` (`AURORA_METRICS_PORT=19840`) and `SQLITE_BUSY_TIMEOUT_MS=8000`; flags new unfixed WAL frame drop at `src/aurora/checkpoint_writer.py#L88-L109`. | Active port = `127.0.0.1:19840`, active timeout = `8000`, latest commit = `c4d5e6f`, active unfixed anchor = `src/aurora/checkpoint_writer.py#L88-L109`. |

---

## 4. One-Command Local Self-Test

### Offline Deterministic Self-Test (Zero API Calls / Zero Quota)

```bash
uv run --project . pytest tests/test_benchmark_suite.py tests/test_distill_stage1.py tests/test_distill_pipeline.py -q
```

### Live End-to-End Distillation Self-Test (Optional)

Export the 3 synthetic sessions to a temporary directory and distill them with either engine:

```bash
# 1. Materialize synthetic Gen-1..Gen-3 Markdown files
uv run --project . python -c "
from pathlib import Path
from tests.fixtures.synthetic_sessions import MULTI_GEN_CONFLICT_SESSIONS
out = Path('.tmp_benchmark')
out.mkdir(exist_ok=True)
for name, text in MULTI_GEN_CONFLICT_SESSIONS:
    (out / name).write_text(text, encoding='utf-8')
print('Wrote', len(MULTI_GEN_CONFLICT_SESSIONS), 'synthetic sessions to', out)
"

# 2. Run distillation (switch --provider to 'external' to benchmark DeepSeek/OpenAI API)
uv run --project . session-handoff distill \
  --inputs .tmp_benchmark/gen1_storage_selection.md .tmp_benchmark/gen2_concurrency_pivot.md .tmp_benchmark/gen3_drain_and_port_migration.md \
  --output .tmp_benchmark/HANDOFF.md \
  --stats-json .tmp_benchmark/HANDOFF_stats.json \
  --provider antigravity \
  --max-bytes 15360
```

Inspect `.tmp_benchmark/HANDOFF.md` and `.tmp_benchmark/HANDOFF_stats.json` to verify compression ratio, latency, token usage, and 100% Later-Wins conflict arbitration.
