"""Route B 4-stage distillation pipeline orchestrator."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from session_handoff.distill.agy_provider import (
    PURE_TEXT_PREAMBLE,
    AgyRunner,
    agy_map_chunks,
    agy_reduce,
    agy_single_pass,
    run_agy_prompt,
)
from session_handoff.distill.models import DistillStats
from session_handoff.distill.stage1_preprocess import preprocess_sessions
from session_handoff.distill.stage2_map import MapRunner, map_chunks_concurrent
from session_handoff.distill.stage3_reduce import ReduceRunner, reduce_to_handoff
from session_handoff.distill.stage4_provenance import (
    SUPPLEMENT_SYSTEM_PROMPT,
    SupplementRunner,
    enforce_utf8_byte_budget,
    find_missing_tail_entities,
    verify_and_supplement_provenance,
)
from session_handoff.settings import (
    DEFAULT_AGY_EFFORT,
    DEFAULT_AGY_MODEL,
    DEFAULT_BASE_URL,
    DEFAULT_MAP_MODEL,
    DEFAULT_REDUCE_MODEL,
)


@dataclass
class DistillConfig:
    api_key: str = ""
    provider: str = "external"  # "antigravity" | "external"
    agy_model: str = DEFAULT_AGY_MODEL
    agy_effort: str = DEFAULT_AGY_EFFORT
    base_url: str = DEFAULT_BASE_URL
    map_model: str = DEFAULT_MAP_MODEL
    reduce_model: str = DEFAULT_REDUCE_MODEL
    max_bytes: int = 15_360
    tail_passthrough_bytes: int = 28_000
    chunk_target_chars: int = 34_000
    agy_single_pass_chars: int = 240_000
    agy_chunk_chars: int = 120_000
    map_concurrency: int = 5
    timeout_sec: float = 180.0
    fallback_reason: str | None = None


def _estimate_cost_cny(
    *,
    chat_prompt_tokens: int,
    chat_completion_tokens: int,
    reasoner_prompt_tokens: int,
    reasoner_completion_tokens: int,
) -> float:
    # DeepSeek standard CNY/1M pricing estimate: chat (2 in / 3 out), reasoner (4 in / 16 out)
    cost = (
        (chat_prompt_tokens * 2.0 + chat_completion_tokens * 3.0)
        + (reasoner_prompt_tokens * 4.0 + reasoner_completion_tokens * 16.0)
    ) / 1_000_000.0
    return round(cost, 6)


async def distill_sessions(
    sessions: Sequence[tuple[str, str]],
    *,
    config: DistillConfig,
    map_runner: MapRunner | None = None,
    reduce_runner: ReduceRunner | None = None,
    supplement_runner: SupplementRunner | None = None,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, DistillStats]:
    """Run all 4 Route B stages on chronologically ordered (name, content) sessions."""
    t0 = time.monotonic()
    effective_provider = (config.provider or "external").strip().lower()

    if effective_provider == "antigravity":
        # Stage 1 with large-window chunk target for agy
        s1 = preprocess_sessions(
            sessions,
            tail_passthrough_bytes=config.tail_passthrough_bytes,
            chunk_target_chars=config.agy_chunk_chars,
        )
        history_text = "\n\n".join(
            f"{c.timeline_label} ({c.source_name})\n{c.text}" for c in s1.history_chunks
        )
        total_cleaned_chars = len(history_text) + len(s1.tail_passthrough_text)

        map_calls = 0
        map_p_tok = 0
        map_c_tok = 0
        if total_cleaned_chars <= config.agy_single_pass_chars:
            draft_md, red_p_tok, red_c_tok, red_calls = await agy_single_pass(
                full_history_text=history_text,
                atomic_facts=s1.atomic_facts,
                tail_passthrough_text=s1.tail_passthrough_text,
                config=config,
                agy_runner=agy_runner,
            )
        else:
            cards, map_p_tok, map_c_tok, map_calls = await agy_map_chunks(
                s1.history_chunks,
                config=config,
                agy_runner=agy_runner,
            )
            draft_md, red_p_tok, red_c_tok, red_calls = await agy_reduce(
                fact_cards=cards,
                atomic_facts=s1.atomic_facts,
                tail_passthrough_text=s1.tail_passthrough_text,
                config=config,
                agy_runner=agy_runner,
            )

        async def _agy_supplement_adapter(prompt: str, _model: str, cfg: DistillConfig) -> tuple[str, int, int]:
            full_prompt = PURE_TEXT_PREAMBLE + SUPPLEMENT_SYSTEM_PROMPT + "\n\n" + prompt
            if agy_runner is not None:
                raw = await agy_runner(full_prompt, cfg)
                if isinstance(raw, tuple):
                    return str(raw[0]), int(raw[1]), int(raw[2])
                return str(raw), 0, 0
            res = await run_agy_prompt(
                full_prompt,
                agy_model=cfg.agy_model,
                agy_effort=cfg.agy_effort,
                timeout_sec=cfg.timeout_sec,
            )
            return res.text, res.input_tokens, res.output_tokens

        verified_md, supplemented, _missing, sup_p_tok, sup_c_tok, sup_calls = (
            await verify_and_supplement_provenance(
                draft_md,
                tail_entities=s1.tail_entities,
                tail_passthrough_text=s1.tail_passthrough_text,
                config=config,
                supplement_runner=supplement_runner or _agy_supplement_adapter,
            )
        )
        final_md = enforce_utf8_byte_budget(verified_md, max_bytes=config.max_bytes)
        missing_after = find_missing_tail_entities(final_md, s1.tail_entities)

        elapsed = round(time.monotonic() - t0, 3)
        output_bytes = len(final_md.encode("utf-8"))
        ratio = round(output_bytes / s1.total_input_bytes, 4) if s1.total_input_bytes > 0 else 0.0
        stats = DistillStats(
            ok=True,
            inputBytes=s1.total_input_bytes,
            outputBytes=output_bytes,
            compressionRatio=ratio,
            elapsedSec=elapsed,
            apiCalls=map_calls + red_calls + sup_calls,
            promptTokens=map_p_tok + red_p_tok + sup_p_tok,
            completionTokens=map_c_tok + red_c_tok + sup_c_tok,
            estimatedCostCny=0.0,
            provenanceSupplemented=supplemented,
            missingTailEntities=missing_after,
            reduceFallbackUsed=False,
            provider="antigravity",
            fallbackReason=config.fallback_reason,
        )
        return final_md, stats

    # External OpenAI-compatible / DeepSeek Route B pipeline
    s1 = preprocess_sessions(
        sessions,
        tail_passthrough_bytes=config.tail_passthrough_bytes,
        chunk_target_chars=config.chunk_target_chars,
    )

    # Stage 2: Concurrent Map via pydantic-ai-slim[openai]
    cards, map_p_tok, map_c_tok, map_calls = await map_chunks_concurrent(
        s1.history_chunks,
        config=config,
        map_runner=map_runner,
    )

    # Stage 3: Global timeline conflict arbitration Reduce (deepseek-reasoner + fallback)
    draft_md, red_p_tok, red_c_tok, red_calls, fallback_used = await reduce_to_handoff(
        fact_cards=cards,
        atomic_facts=s1.atomic_facts,
        tail_passthrough_text=s1.tail_passthrough_text,
        config=config,
        reduce_runner=reduce_runner,
    )

    # Stage 4: Code-level provenance coverage verification + UTF-8 byte ceiling guard
    verified_md, supplemented, missing_after, sup_p_tok, sup_c_tok, sup_calls = (
        await verify_and_supplement_provenance(
            draft_md,
            tail_entities=s1.tail_entities,
            tail_passthrough_text=s1.tail_passthrough_text,
            config=config,
            supplement_runner=supplement_runner,
        )
    )

    final_md = enforce_utf8_byte_budget(verified_md, max_bytes=config.max_bytes)
    missing_after = find_missing_tail_entities(final_md, s1.tail_entities)

    elapsed = round(time.monotonic() - t0, 3)
    output_bytes = len(final_md.encode("utf-8"))
    ratio = round(output_bytes / s1.total_input_bytes, 4) if s1.total_input_bytes > 0 else 0.0

    chat_p = map_p_tok + sup_p_tok + (red_p_tok if fallback_used else 0)
    chat_c = map_c_tok + sup_c_tok + (red_c_tok if fallback_used else 0)
    reas_p = 0 if fallback_used else red_p_tok
    reas_c = 0 if fallback_used else red_c_tok

    stats = DistillStats(
        ok=True,
        inputBytes=s1.total_input_bytes,
        outputBytes=output_bytes,
        compressionRatio=ratio,
        elapsedSec=elapsed,
        apiCalls=map_calls + red_calls + sup_calls,
        promptTokens=map_p_tok + red_p_tok + sup_p_tok,
        completionTokens=map_c_tok + red_c_tok + sup_c_tok,
        estimatedCostCny=_estimate_cost_cny(
            chat_prompt_tokens=chat_p,
            chat_completion_tokens=chat_c,
            reasoner_prompt_tokens=reas_p,
            reasoner_completion_tokens=reas_c,
        ),
        provenanceSupplemented=supplemented,
        missingTailEntities=missing_after,
        reduceFallbackUsed=fallback_used,
        provider="external",
        fallbackReason=config.fallback_reason,
    )
    return final_md, stats


def default_stats_path(output_path: Path) -> Path:
    """Derive companion *_stats.json path for a HANDOFF.md output file."""
    return output_path.with_name(f"{output_path.stem}_stats.json")


async def distill_files(
    input_paths: Sequence[Path],
    *,
    output_path: Path,
    config: DistillConfig,
    stats_path: Path | None = None,
    map_runner: MapRunner | None = None,
    reduce_runner: ReduceRunner | None = None,
    supplement_runner: SupplementRunner | None = None,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, DistillStats]:
    """Read input Markdown files in exact positional order, distill, and write output + optional stats.json."""
    sessions: list[tuple[str, str]] = []
    for path in input_paths:
        sessions.append((path.name, path.read_text(encoding="utf-8", errors="replace")))

    handoff_md, stats = await distill_sessions(
        sessions,
        config=config,
        map_runner=map_runner,
        reduce_runner=reduce_runner,
        supplement_runner=supplement_runner,
        agy_runner=agy_runner,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(handoff_md, encoding="utf-8")

    if stats_path is not None:
        stats_path.parent.mkdir(parents=True, exist_ok=True)
        stats_path.write_text(stats.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return handoff_md, stats
