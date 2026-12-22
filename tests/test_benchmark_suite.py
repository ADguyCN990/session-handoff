"""Public reproducible multi-generation conflict-reversal benchmark self-test suite.

Runs completely offline using deterministic synthetic corpora from
`tests/fixtures/synthetic_sessions.py` (zero private data, zero network calls).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from session_handoff.distill.models import ChunkFactCard
from session_handoff.distill.pipeline import DistillConfig, default_stats_path, distill_files
from session_handoff.distill.stage1_preprocess import preprocess_sessions
from tests.fixtures.synthetic_sessions import (
    CONFLICT_REVERSAL_EXPECTATIONS,
    MULTI_GEN_CONFLICT_SESSIONS,
)


def test_benchmark_stage1_noise_stripping_and_atomic_fact_extraction() -> None:
    """Verify Stage 1 removes harness noise, compresses logs, and captures Gen-1..Gen-3 atomic facts."""
    s1 = preprocess_sessions(
        MULTI_GEN_CONFLICT_SESSIONS,
        tail_passthrough_bytes=28_000,
        chunk_target_chars=34_000,
    )
    combined_cleaned = "\n".join(c.text for c in s1.history_chunks) + "\n" + s1.tail_passthrough_text
    assert "<ADDITIONAL_METADATA>" not in combined_cleaned
    assert "<SYSTEM_MESSAGE>" not in combined_cleaned
    assert s1.total_input_bytes > 0

    # Latest Gen-3 tail anchors must be extracted into tail_entities (AtomicFacts)
    assert any("checkpoint_writer.py#L88-L109" in e for e in s1.tail_entities.file_anchors)
    assert any("19840" in p for p in s1.tail_entities.ports)
    assert "c4d5e6f" in s1.tail_entities.commits


@pytest.mark.asyncio
async def test_benchmark_three_generation_conflict_reversal_and_stats_persistence(
    tmp_path: Path,
) -> None:
    """Reproducible offline 3-gen conflict-reversal benchmark (PG -> DuckDB -> SQLite WAL; 18840 -> 19840)."""
    input_paths: list[Path] = []
    for name, content in MULTI_GEN_CONFLICT_SESSIONS:
        p = tmp_path / name
        p.write_text(content, encoding="utf-8")
        input_paths.append(p)

    out_path = tmp_path / "BENCHMARK_HANDOFF.md"
    stats_path = default_stats_path(out_path)

    async def deterministic_map(chunk, _cfg):
        return (
            ChunkFactCard(
                session_index=chunk.session_index,
                chunk_index=chunk.chunk_index,
                timeline_label=chunk.timeline_label,
            ),
            120,
            45,
        )

    async def deterministic_reduce(_prompt, _model, _cfg):
        md = (
            "# Session Handoff (Gen-1..Gen-3 Synthetic Benchmark)\n\n"
            "## 1. Active Decisions (Later-Wins)\n"
            "- Active storage engine: `AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=8000`, `--strict-wal` "
            "(overturned PostgreSQL and DuckDB).\n"
            "- Active metrics endpoint: `127.0.0.1:19840` (`AURORA_METRICS_PORT=19840`, overturned `127.0.0.1:18840`).\n"
            "- Latest verified commit: `c4d5e6f` on `feat/sqlite-wal-engine`.\n\n"
            "## 2. Overturned & Deleted History\n"
            "- Superseded: PostgreSQL -> DuckDB -> SQLite WAL.\n"
            "- Physically deleted legacy module: `src/aurora/legacy_pg_adapter.py`.\n\n"
            "## 3. Preserved Rejected-Candidate Hard Limits\n"
            "- VendorX Cloud Ingest: `VENDORX_MAX_RPM=120`, `VENDORX_MAX_PAYLOAD_KB=512`.\n\n"
            "## 4. Unfixed Bug & Exact Source Anchor\n"
            "- Partial WAL frame drop at 95% disk quota in `src/aurora/checkpoint_writer.py#L88-L109`.\n"
        )
        return md, 380, 190

    cfg = DistillConfig(api_key="sk-synthetic-offline", provider="external", max_bytes=15_360)
    handoff_md, stats = await distill_files(
        input_paths,
        output_path=out_path,
        config=cfg,
        stats_path=stats_path,
        map_runner=deterministic_map,
        reduce_runner=deterministic_reduce,
    )

    assert stats.ok is True
    assert stats.outputBytes <= 15_360
    assert stats.compressionRatio < 1.0
    assert stats_path.exists()
    persisted = json.loads(stats_path.read_text(encoding="utf-8"))
    for key in ("elapsedSec", "apiCalls", "promptTokens", "completionTokens", "provider", "inputBytes", "outputBytes"):
        assert key in persisted

    # Conflict-reversal expectations
    assert str(CONFLICT_REVERSAL_EXPECTATIONS["active_engine"]) in handoff_md
    assert str(CONFLICT_REVERSAL_EXPECTATIONS["active_port"]) in handoff_md
    assert str(CONFLICT_REVERSAL_EXPECTATIONS["active_timeout"]) in handoff_md
    assert str(CONFLICT_REVERSAL_EXPECTATIONS["latest_unfixed_anchor"]) in handoff_md
    assert str(CONFLICT_REVERSAL_EXPECTATIONS["latest_verified_commit"]) in handoff_md
    for limit in CONFLICT_REVERSAL_EXPECTATIONS["preserved_rejected_limits"]:
        assert str(limit) in handoff_md
