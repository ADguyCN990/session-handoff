"""Offline tests for Route B Stage 2-4 distillation pipeline (Map, Reduce, Provenance, Byte Guard)."""

from __future__ import annotations

import json
import pytest

from tests.fixtures.synthetic_sessions import SESSION_1_MD, SESSION_2_MD
from session_handoff.distill.models import AtomicFactIndex, ChunkFactCard, DecisionRecord
from session_handoff.distill.pipeline import DistillConfig, distill_sessions
from session_handoff.distill.stage2_map import map_chunks_concurrent
from session_handoff.distill.stage3_reduce import ModelUnsupportedError, reduce_to_handoff
from session_handoff.distill.stage4_provenance import (
    enforce_utf8_byte_budget,
    find_missing_tail_entities,
    verify_and_supplement_provenance,
)


@pytest.mark.asyncio
async def test_full_pipeline_concurrent_map_reasoner_reduce_and_stats() -> None:
    """End-to-end Route B pipeline with synthetic sessions, double reversal, and tombstone preservation."""
    map_calls: list[str] = []
    reduce_calls: list[str] = []

    async def fake_map_fn(chunk, _cfg):
        map_calls.append(chunk.timeline_label)
        return (
            ChunkFactCard(
                session_index=chunk.session_index,
                chunk_index=chunk.chunk_index,
                timeline_label=chunk.timeline_label,
                decisions=[
                    DecisionRecord(
                        topic="storage engine",
                        decision="Switch to DuckDB (AURORA_ENGINE=duckdb)",
                        supersedes="PostgreSQL on 127.0.0.1:5432",
                        user_override_of_ai=True,
                        status="superseded",
                    )
                ],
                metrics_and_thresholds=[
                    "VendorX Cloud Ingest (rejected): VENDORX_MAX_RPM=120, VENDORX_MAX_PAYLOAD_KB=512, P99=380ms, score 71/100"
                ],
                deleted_baggage=["src/aurora/legacy_pg_adapter.py (commit a1b2c3d)"],
                open_bugs=[],
                constraints_and_redlines=["Single-node desktop install; no heavy external DB"],
            ),
            400,
            150,
        )

    async def fake_reduce_fn(prompt: str, model_name: str, _cfg):
        reduce_calls.append(model_name)
        assert "VENDORX_MAX_RPM=120" in prompt
        assert "src/aurora/worker_pool.py#L214-L238" in prompt
        md = (
            "# Session Handoff\n\n"
            "## 1. 当前定案与架构状态\n"
            "- Active storage engine: SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`, `--strict-wal`), commit `9f8e7d6`.\n\n"
            "## 2. 🚫 已推翻废案墓碑（严禁复活）\n"
            "- PostgreSQL (`127.0.0.1:5432`): user rejected as too heavy for desktop; `src/aurora/legacy_pg_adapter.py` deleted in `a1b2c3d`.\n"
            "- DuckDB (`AURORA_ENGINE=duckdb`): overturned due to concurrent MCP write-lock conflicts.\n"
            "- VendorX Cloud Ingest: rejected.\n\n"
            "## 3. 实测指标、第三方 API 硬阈值与避坑账本\n"
            "- VendorX (rejected): `VENDORX_MAX_RPM=120`, `VENDORX_MAX_PAYLOAD_KB=512`, P99 380ms (71/100).\n"
            "- SQLite WAL (active): P99 4.2ms (96/100).\n\n"
            "## 4. 关键参数、端口、目录与红线\n"
            "- Local metrics server: `127.0.0.1:18840`, flag `--strict-wal`.\n\n"
            "## 5. 未修 Bug 与精确源码锚点\n"
            "- Shutdown race condition in `src/aurora/worker_pool.py#L214-L238` when SIGTERM arrives mid-checkpoint.\n\n"
            "## 6. 最新进度与下一步行动\n"
            "- Add `asyncio.Event` drain barrier in `src/aurora/worker_pool.py#L214-L238`.\n"
        )
        return md, 1200, 350

    cfg = DistillConfig(
        api_key="sk-test-offline",
        base_url="https://api.deepseek.com",
        map_model="deepseek-chat",
        reduce_model="deepseek-reasoner",
        max_bytes=15360,
        tail_passthrough_bytes=1200,
        chunk_target_chars=800,
    )
    handoff_md, stats = await distill_sessions(
        [("session_1.md", SESSION_1_MD), ("session_2.md", SESSION_2_MD)],
        config=cfg,
        map_runner=fake_map_fn,
        reduce_runner=fake_reduce_fn,
    )

    assert len(map_calls) >= 1
    assert reduce_calls == ["deepseek-reasoner"]
    assert "🚫 已推翻废案墓碑" in handoff_md
    assert "AURORA_ENGINE=sqlite_wal" in handoff_md
    assert "VENDORX_MAX_RPM=120" in handoff_md
    assert "src/aurora/worker_pool.py#L214-L238" in handoff_md
    assert len(handoff_md.encode("utf-8")) <= 15360

    assert stats.ok is True
    assert stats.inputBytes > 0
    assert stats.outputBytes == len(handoff_md.encode("utf-8"))
    assert stats.apiCalls == len(map_calls) + 1
    assert stats.promptTokens == len(map_calls) * 400 + 1200
    assert stats.completionTokens == len(map_calls) * 150 + 350
    assert stats.estimatedCostCny > 0
    assert stats.provenanceSupplemented is False


@pytest.mark.asyncio
async def test_reduce_falls_back_to_map_model_when_reasoner_unsupported() -> None:
    attempted: list[str] = []

    async def flaky_reduce_fn(prompt: str, model_name: str, _cfg):
        attempted.append(model_name)
        if model_name == "deepseek-reasoner":
            raise ModelUnsupportedError("404 model deepseek-reasoner not found")
        return "# Session Handoff\n\nFallback succeeded with map_model.\n", 500, 100

    cfg = DistillConfig(
        api_key="sk-test-offline",
        base_url="https://custom.provider.local/v1",
        map_model="custom-chat",
        reduce_model="deepseek-reasoner",
    )
    text, p_tok, c_tok, calls, fallback_used = await reduce_to_handoff(
        fact_cards=[],
        atomic_facts=AtomicFactIndex(),
        tail_passthrough_text="Latest state.",
        config=cfg,
        reduce_runner=flaky_reduce_fn,
    )

    assert attempted == ["deepseek-reasoner", "custom-chat"]
    assert fallback_used is True
    assert "Fallback succeeded" in text
    assert calls == 1
    assert p_tok == 500 and c_tok == 100


@pytest.mark.asyncio
async def test_stage4_provenance_detects_missing_tail_entities_and_supplements() -> None:
    tail_entities = AtomicFactIndex(
        file_anchors=["src/aurora/worker_pool.py#L214-L238"],
        ports=[":18840"],
        commits=["9f8e7d6"],
    )
    # Deliberately omit the file anchor and commit SHA
    incomplete_handoff = (
        "# Session Handoff\n\n"
        "## 1. 当前定案与架构状态\n"
        "- Metrics on 127.0.0.1:18840.\n"
    )
    missing = find_missing_tail_entities(incomplete_handoff, tail_entities)
    assert "src/aurora/worker_pool.py#L214-L238" in missing
    assert "9f8e7d6" in missing
    assert ":18840" not in missing

    supp_calls = 0

    async def fake_supplement(prompt: str, model_name: str, _cfg):
        nonlocal supp_calls
        supp_calls += 1
        assert "src/aurora/worker_pool.py#L214-L238" in prompt
        # Simulate LLM returning only one of the two missing items; deterministic guard must catch the rest
        return "- Unfixed bug anchor: `src/aurora/worker_pool.py#L214-L238` (SIGTERM shutdown race).", 200, 60

    cfg = DistillConfig(api_key="sk-test-offline", max_bytes=15360)
    final_md, supplemented, remaining, p_tok, c_tok, calls = await verify_and_supplement_provenance(
        incomplete_handoff,
        tail_entities=tail_entities,
        tail_passthrough_text=SESSION_2_MD,
        config=cfg,
        supplement_runner=fake_supplement,
    )

    assert supp_calls == 1
    assert calls == 1
    assert supplemented is True
    assert "src/aurora/worker_pool.py#L214-L238" in final_md
    assert "9f8e7d6" in final_md  # Caught by deterministic provenance fallback
    assert remaining == []
    assert p_tok == 200 and c_tok == 60


def test_utf8_byte_budget_guard_handles_heavy_multibyte_chinese() -> None:
    filler = "这是一段用于测试多字节中文 UTF-8 截断守卫的冗长背景描述，包含大量历史过程细节。\n" * 400
    huge_doc = (
        "# Session Handoff\n\n"
        "## 1. 当前定案与架构状态\n"
        f"{filler}\n"
        "## 2. 🚫 已推翻废案墓碑（严禁复活）\n"
        "- 严禁复活 PostgreSQL 与 DuckDB 废案。\n\n"
        "## 5. 未修 Bug 与精确源码锚点\n"
        "- `src/aurora/worker_pool.py#L214-L238` 存在关机竞态。\n"
    )
    assert len(huge_doc.encode("utf-8")) > 15360

    bounded = enforce_utf8_byte_budget(huge_doc, max_bytes=15360)
    raw = bounded.encode("utf-8")
    assert len(raw) <= 15360
    assert raw.decode("utf-8") == bounded
    # High-priority tombstone and bug sections must survive trimming
    assert "🚫 已推翻废案墓碑" in bounded
    assert "src/aurora/worker_pool.py#L214-L238" in bounded

    # Tight budget test
    tight = enforce_utf8_byte_budget(huge_doc, max_bytes=1024)
    assert len(tight.encode("utf-8")) <= 1024


@pytest.mark.asyncio
async def test_stage2_map_uses_pydantic_ai_prompted_output_without_json_schema() -> None:
    """Verify real pydantic-ai-slim Agent + PromptedOutput works offline with FunctionModel."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from session_handoff.distill.models import HistoryChunk

    def fake_model_fn(messages, info):
        payload = {
            "session_index": 1,
            "chunk_index": 1,
            "timeline_label": "[Session #1 / Chunk #1]",
            "decisions": [
                {
                    "topic": "storage",
                    "decision": "Use DuckDB",
                    "supersedes": "PostgreSQL",
                    "user_override_of_ai": True,
                    "status": "active",
                }
            ],
            "metrics_and_thresholds": ["VENDORX_MAX_RPM=120"],
            "deleted_baggage": ["src/aurora/legacy_pg_adapter.py"],
            "open_bugs": [],
            "constraints_and_redlines": ["Desktop single-node"],
        }
        return ModelResponse(parts=[TextPart(content=json.dumps(payload))])

    chunk = HistoryChunk(
        session_index=1,
        chunk_index=1,
        timeline_label="[Session #1 / Chunk #1]",
        source_name="session_1.md",
        text=SESSION_1_MD,
    )
    cfg = DistillConfig(api_key="sk-test-offline")
    cards, p_tok, c_tok, calls = await map_chunks_concurrent(
        [chunk],
        config=cfg,
        model_override=FunctionModel(fake_model_fn),
    )

    assert calls == 1
    assert len(cards) == 1
    assert cards[0].decisions[0].user_override_of_ai is True
    assert "VENDORX_MAX_RPM=120" in cards[0].metrics_and_thresholds
