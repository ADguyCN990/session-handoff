"""Tests for Route B Stage 1 deterministic preprocessing, atomic fact indexing, and tail pass-through."""

from __future__ import annotations

from tests.fixtures.synthetic_sessions import SESSION_1_MD, SESSION_2_MD
from session_handoff.distill.stage1_preprocess import (
    extract_atomic_facts,
    preprocess_sessions,
    strip_noise,
)


def test_strip_noise_removes_system_tags_folds_long_logs_and_deduplicates() -> None:
    cleaned = strip_noise(SESSION_1_MD)

    assert "<ADDITIONAL_METADATA>" not in cleaned
    assert "<SYSTEM_MESSAGE>" not in cleaned
    assert "Injected hook context" not in cleaned
    assert "[collapsed" in cleaned
    # Repeated large prompt appears once verbatim, second time folded
    assert cleaned.count("Aurora pipeline") == 1
    assert "[duplicate block omitted" in cleaned


def test_extract_atomic_facts_captures_files_ports_commits_envs_and_flags() -> None:
    combined = strip_noise(SESSION_1_MD) + "\n" + strip_noise(SESSION_2_MD)
    facts = extract_atomic_facts(combined)

    assert any("src/aurora/worker_pool.py#L214-L238" in f for f in facts.file_anchors)
    assert any("src/aurora/legacy_pg_adapter.py" in f for f in facts.file_anchors)
    assert any("18840" in p for p in facts.ports)
    assert any("5432" in p for p in facts.ports)
    assert "a1b2c3d" in facts.commits
    assert "9f8e7d6" in facts.commits
    assert any("VENDORX_MAX_RPM=120" in e for e in facts.env_and_params)
    assert any("SQLITE_BUSY_TIMEOUT_MS=5000" in e for e in facts.env_and_params)
    assert "--strict-wal" in facts.cli_flags


def test_preprocess_sessions_carves_tail_passthrough_and_extracts_tail_entities() -> None:
    result = preprocess_sessions(
        [("session_1.md", SESSION_1_MD), ("session_2.md", SESSION_2_MD)],
        tail_passthrough_bytes=1200,
        chunk_target_chars=800,
    )

    assert result.total_input_bytes == len(SESSION_1_MD.encode("utf-8")) + len(
        SESSION_2_MD.encode("utf-8")
    )
    # Tail pass-through comes verbatim from the LAST session and retains the unfixed bug anchor
    assert "src/aurora/worker_pool.py#L214-L238" in result.tail_passthrough_text
    assert "127.0.0.1:18840" in result.tail_passthrough_text
    assert "9f8e7d6" in result.tail_passthrough_text

    # Tail entities are extracted specifically from tail pass-through for Stage 4 provenance
    assert any("src/aurora/worker_pool.py#L214-L238" in f for f in result.tail_entities.file_anchors)
    assert any("18840" in p for p in result.tail_entities.ports)
    assert "9f8e7d6" in result.tail_entities.commits

    # History before tail is split into chronologically labeled chunks
    assert len(result.history_chunks) >= 1
    assert result.history_chunks[0].timeline_label.startswith("[Session #1 / Chunk #1]")


def test_split_tail_passthrough_caps_oversized_single_tail_turn() -> None:
    """Even a single 50KB final turn must never exceed tail_passthrough_bytes."""
    from session_handoff.distill.stage1_preprocess import split_tail_passthrough

    huge_turn = "### 🤖 Assistant (2026-12-20 10:00:00)\n\n" + ("A" * 5000 + "\n\n") * 10
    head, tail = split_tail_passthrough(huge_turn, tail_passthrough_bytes=6000)

    assert len(tail.encode("utf-8")) <= 6000
    assert len(tail) > 0
    assert len(head) > 0
