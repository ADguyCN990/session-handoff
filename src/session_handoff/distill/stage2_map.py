"""Stage 2: Concurrent Map via pydantic-ai-slim[openai] + PromptedOutput(ChunkFactCard)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from session_handoff.distill.models import ChunkFactCard, HistoryChunk

MAP_SYSTEM_PROMPT = """You are a forensic engineering archivist extracting a high-density structured fact card from ONE chronological chunk of a multi-session conversation.

Rules:
1. Preserve exact literal identifiers: file paths with line numbers (`path/to/file.py#L10-L20`), ports (`:18800`), commit SHAs, CLI flags (`--strict`), and `ALL_CAPS` env vars with numeric values.
2. Explicitly record every architectural/design decision AND mark `user_override_of_ai=true` whenever the user rejected or corrected an AI proposal.
3. Preserve ALL empirical benchmarks, scores, and third-party API hard thresholds/limits/env pitfalls in `metrics_and_thresholds` — EVEN IF that candidate was later rejected.
4. Record physically deleted files/modules/legacy workarounds in `deleted_baggage`.
5. Record unresolved bugs with exact file:line anchors in `open_bugs`.
6. Output ONLY valid JSON conforming to the requested schema."""

MapRunner = Callable[[HistoryChunk, Any], Awaitable[tuple[ChunkFactCard, int, int]]]


def _build_map_agent(config: Any, model_override: Any | None = None) -> Agent[None, ChunkFactCard]:
    if model_override is not None:
        model = model_override
    else:
        provider = OpenAIProvider(base_url=config.base_url, api_key=config.api_key)
        model = OpenAIChatModel(config.map_model, provider=provider)
    return Agent(
        model=model,
        output_type=PromptedOutput(ChunkFactCard),
        system_prompt=MAP_SYSTEM_PROMPT,
        retries=2,
    )


async def _default_map_chunk(
    chunk: HistoryChunk,
    config: Any,
    agent: Agent[None, ChunkFactCard],
) -> tuple[ChunkFactCard, int, int]:
    user_prompt = (
        f"Timeline label: {chunk.timeline_label}\n"
        f"session_index={chunk.session_index}, chunk_index={chunk.chunk_index}\n"
        f"Source: {chunk.source_name}\n\n"
        f"--- TRANSCRIPT CHUNK ---\n{chunk.text}\n--- END CHUNK ---"
    )
    result = await agent.run(user_prompt)
    card = result.output
    card.session_index = chunk.session_index
    card.chunk_index = chunk.chunk_index
    card.timeline_label = chunk.timeline_label
    raw_usage = result.usage
    if hasattr(raw_usage, "input_tokens") or hasattr(raw_usage, "request_tokens"):
        usage = raw_usage
    else:
        usage = raw_usage() if callable(raw_usage) else raw_usage
    p_tok = int(getattr(usage, "request_tokens", None) or getattr(usage, "input_tokens", 0) or 0)
    c_tok = int(getattr(usage, "response_tokens", None) or getattr(usage, "output_tokens", 0) or 0)
    return card, p_tok, c_tok


async def map_chunks_concurrent(
    chunks: list[HistoryChunk],
    *,
    config: Any,
    map_runner: MapRunner | None = None,
    model_override: Any | None = None,
) -> tuple[list[ChunkFactCard], int, int, int]:
    """Concurrently map ordered chunks into ChunkFactCards, returning (cards, prompt_tokens, completion_tokens, api_calls)."""
    if not chunks:
        return [], 0, 0, 0

    max_concurrency = max(1, min(6, int(getattr(config, "map_concurrency", 5))))
    sem = asyncio.Semaphore(max_concurrency)
    agent = None if map_runner is not None else _build_map_agent(config, model_override=model_override)

    async def _run_one(chunk: HistoryChunk) -> tuple[ChunkFactCard, int, int]:
        async with sem:
            if map_runner is not None:
                return await map_runner(chunk, config)
            assert agent is not None
            return await _default_map_chunk(chunk, config, agent)

    results = await asyncio.gather(*(_run_one(c) for c in chunks))
    cards: list[ChunkFactCard] = []
    total_prompt = 0
    total_completion = 0
    for card, p_tok, c_tok in results:
        cards.append(card)
        total_prompt += p_tok
        total_completion += c_tok

    cards.sort(key=lambda c: (c.session_index, c.chunk_index))
    return cards, total_prompt, total_completion, len(chunks)
