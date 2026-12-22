"""Stage 3: Global timeline conflict arbitration Reduce via deepseek-reasoner (with map_model fallback)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from openai import APIStatusError, AsyncOpenAI, BadRequestError, NotFoundError

from session_handoff.distill.models import AtomicFactIndex, ChunkFactCard

REDUCE_SYSTEM_PROMPT = """You are the final global timeline conflict arbitrator producing a crisp, lossless, conflict-free `HANDOFF.md` for a successor engineering session.

Strict Rules:
1. **Later-Wins Causal Arbitration**: Read all `[Session #s / Chunk #k]` fact cards in strict chronological order, followed by the verbatim **Tail Pass-Through Zone** (highest authority). Whenever a later chunk or the tail zone overturns an earlier proposal (including multi-turn double reversals), NEVER mix the old rejected approach into the active plan.
2. **Tombstone Section Mandatory**: You MUST include `## 2. 🚫 已推翻废案墓碑（严禁复活）` listing every rejected/superseded plan, who overturned it (especially user overrides), and why — so the next session never resurrects dead ideas.
3. **Preserve Empirical Thresholds**: Keep all measured scores and third-party API hard limits / env vars / pitfalls in `## 3. 实测指标、第三方 API 硬阈值与避坑账本` even if the candidate was rejected.
4. **Exact Literal & Contract Fidelity**: Preserve verbatim:
   - Exact file paths with `#L` / `:line` anchors, ports, commit SHAs, CLI flags, env var values, and deleted legacy files.
   - Full service domains, HTTP/RPC endpoint paths, and expected HTTP status codes (e.g. 200 / 400 / 404 / 429).
   - CLI gate exit codes (e.g. exit `0`, exit `2`) and exact fail-closed conditions.
   - State-transition trigger threshold conditions (e.g. `>= N`, cooldowns, timeouts, retry limits).
   - Unidirectional module dependency direction redlines (e.g. `A -> B` allowed, reverse import forbidden).
5. **Output Plain Markdown Only**: Output clean Markdown directly (no wrapping code fence around the whole document). Stay concise and well under the target byte budget."""

ReduceRunner = Callable[[str, str, Any], Awaitable[tuple[str, int, int]]]


class ModelUnsupportedError(RuntimeError):
    """Raised when the configured reduce_model is unsupported by the target provider."""


def build_reduce_prompt(
    *,
    fact_cards: list[ChunkFactCard],
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    max_bytes: int,
) -> str:
    cards_json = json.dumps(
        [c.model_dump() for c in fact_cards],
        ensure_ascii=False,
        indent=2,
    )
    target_hint = max(2048, int(max_bytes * 0.85))
    return (
        f"Target UTF-8 size budget: strictly <= {max_bytes} bytes (aim for <= {target_hint} bytes).\n\n"
        "Required Markdown sections:\n"
        "# Session Handoff\n"
        "## 1. 当前定案与架构状态\n"
        "## 2. 🚫 已推翻废案墓碑（严禁复活）\n"
        "## 3. 实测指标、第三方 API 硬阈值与避坑账本\n"
        "## 4. 关键参数、端口、目录与红线\n"
        "## 5. 未修 Bug 与精确源码锚点\n"
        "## 6. 最新进度与下一步行动\n\n"
        "=== CHRONOLOGICAL CHUNK FACT CARDS (OLDEST -> NEWEST) ===\n"
        f"{cards_json}\n\n"
        "=== DETERMINISTIC ATOMIC FACT LEDGER ===\n"
        f"{atomic_facts.to_compact_markdown()}\n\n"
        "=== VERBATIM TAIL PASS-THROUGH ZONE (HIGHEST AUTHORITY LATEST STATE) ===\n"
        f"{tail_passthrough_text}\n"
    )


async def _default_reduce_call(prompt: str, model_name: str, config: Any) -> tuple[str, int, int]:
    """Call OpenAI-compatible chat completions in plain text/Markdown mode (DeepSeek-reasoner safe)."""
    client = AsyncOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        timeout=getattr(config, "timeout_sec", 120.0),
    )
    try:
        # Plain text/Markdown output only: NEVER pass response_format=json_schema or forced tool_choice
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": REDUCE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        )
    except (NotFoundError, BadRequestError) as exc:
        msg = str(exc).lower()
        if any(tok in msg for tok in ("model", "not found", "does not exist", "unsupported", "invalid")):
            raise ModelUnsupportedError(str(exc)) from exc
        raise
    except APIStatusError as exc:
        if exc.status_code in (400, 404) and "model" in str(exc).lower():
            raise ModelUnsupportedError(str(exc)) from exc
        raise
    finally:
        await client.close()

    content = (resp.choices[0].message.content or "").strip()
    usage = resp.usage
    p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    return content, p_tok, c_tok


async def reduce_to_handoff(
    *,
    fact_cards: list[ChunkFactCard],
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    reduce_runner: ReduceRunner | None = None,
) -> tuple[str, int, int, int, bool]:
    """Run Stage 3 global conflict arbitration Reduce with automatic fallback to map_model."""
    prompt = build_reduce_prompt(
        fact_cards=fact_cards,
        atomic_facts=atomic_facts,
        tail_passthrough_text=tail_passthrough_text,
        max_bytes=int(getattr(config, "max_bytes", 15360)),
    )
    runner = reduce_runner or _default_reduce_call
    primary_model = config.reduce_model
    fallback_model = config.map_model

    try:
        text, p_tok, c_tok = await runner(prompt, primary_model, config)
        return text, p_tok, c_tok, 1, False
    except ModelUnsupportedError:
        if fallback_model == primary_model:
            raise
        text, p_tok, c_tok = await runner(prompt, fallback_model, config)
        return text, p_tok, c_tok, 1, True
