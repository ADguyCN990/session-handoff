"""Antigravity native quota provider using official `agy` CLI over UTF-8 stdin pipe."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from typing import Any

from session_handoff.distill.models import AtomicFactIndex, ChunkFactCard, HistoryChunk
from session_handoff.distill.stage2_map import MAP_SYSTEM_PROMPT
from session_handoff.distill.stage3_reduce import REDUCE_SYSTEM_PROMPT, build_reduce_prompt

AgyRunner = Callable[[str, Any], Awaitable[str]]

PURE_TEXT_PREAMBLE = (
    "IMPORTANT: You are operating in pure text distillation mode. "
    "Do NOT call any tools, read local files, or execute commands. "
    "Rely solely on the transcript content provided below and output ONLY the requested result.\n\n"
)


class AgyCliError(RuntimeError):
    """Raised when the official `agy` CLI is missing, times out, or fails."""


async def run_agy_prompt(
    prompt: str,
    *,
    agy_model: str = "",
    agy_effort: str = "",
    timeout_sec: float = 180.0,
) -> str:
    """Invoke official `agy` headlessly, piping the full UTF-8 prompt via stdin (zero argv size limit)."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise AgyCliError(
            "Official `agy` CLI was not found on PATH. Install Antigravity CLI or switch provider to 'external'."
        )

    cmd = [agy_bin, "--disable-slash-commands", "--output-format", "text"]
    if agy_model.strip():
        cmd.extend(["--model", agy_model.strip()])
    if agy_effort.strip():
        cmd.extend(["--effort", agy_effort.strip()])

    env = os.environ.copy()
    env["SESSION_HANDOFF_DISTILL_SUBPROCESS"] = "1"
    env["PYTHONUTF8"] = "1"

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=tempfile.gettempdir(),
        env=env,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(input=prompt.encode("utf-8")),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise AgyCliError(f"`agy` timed out after {timeout_sec:.0f}s.") from exc

    stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        detail = stderr_text or stdout_text or f"exit code {proc.returncode}"
        raise AgyCliError(f"`agy` failed (exit {proc.returncode}): {detail[:400]}")

    if not stdout_text:
        raise AgyCliError("`agy` returned empty output.")

    return stdout_text


async def _invoke_agy(prompt: str, config: Any, agy_runner: AgyRunner | None) -> str:
    if agy_runner is not None:
        return await agy_runner(prompt, config)
    return await run_agy_prompt(
        prompt,
        agy_model=getattr(config, "agy_model", ""),
        agy_effort=getattr(config, "agy_effort", ""),
        timeout_sec=float(getattr(config, "timeout_sec", 180.0)),
    )


def build_agy_single_pass_prompt(
    *,
    full_history_text: str,
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    max_bytes: int,
) -> str:
    target_hint = max(2048, int(max_bytes * 0.85))
    return (
        PURE_TEXT_PREAMBLE
        + REDUCE_SYSTEM_PROMPT
        + "\n\n"
        + f"Target UTF-8 size budget: strictly <= {max_bytes} bytes (aim for <= {target_hint} bytes).\n\n"
        + "Required Markdown sections:\n"
        + "# Session Handoff\n"
        + "## 1. 当前定案与架构状态\n"
        + "## 2. 🚫 已推翻废案墓碑（严禁复活）\n"
        + "## 3. 实测指标、第三方 API 硬阈值与避坑账本\n"
        + "## 4. 关键参数、端口、目录与红线\n"
        + "## 5. 未修 Bug 与精确源码锚点\n"
        + "## 6. 最新进度与下一步行动\n\n"
        + "=== DETERMINISTIC ATOMIC FACT LEDGER ===\n"
        + f"{atomic_facts.to_compact_markdown()}\n\n"
        + "=== CHRONOLOGICAL CLEANED HISTORY (OLDEST -> NEWEST) ===\n"
        + f"{full_history_text}\n\n"
        + "=== VERBATIM TAIL PASS-THROUGH ZONE (HIGHEST AUTHORITY LATEST STATE) ===\n"
        + f"{tail_passthrough_text}\n"
    )


def _parse_chunk_card_json(raw_text: str, chunk: HistoryChunk) -> ChunkFactCard:
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start : brace_end + 1]
    try:
        data = json.loads(cleaned)
        card = ChunkFactCard.model_validate(data)
        card.session_index = chunk.session_index
        card.chunk_index = chunk.chunk_index
        card.timeline_label = chunk.timeline_label
        return card
    except Exception:  # noqa: BLE001
        return ChunkFactCard(
            session_index=chunk.session_index,
            chunk_index=chunk.chunk_index,
            timeline_label=chunk.timeline_label,
            constraints_and_redlines=[raw_text[:2000]],
        )


async def agy_map_chunks(
    chunks: list[HistoryChunk],
    *,
    config: Any,
    agy_runner: AgyRunner | None = None,
) -> tuple[list[ChunkFactCard], int]:
    """Map large (~120K char) chunks via official `agy` with bounded concurrency."""
    if not chunks:
        return [], 0

    sem = asyncio.Semaphore(2)

    async def _map_one(chunk: HistoryChunk) -> ChunkFactCard:
        async with sem:
            prompt = (
                PURE_TEXT_PREAMBLE
                + "TASK: EXTRACT_CHUNK_FACT_CARD\n"
                + MAP_SYSTEM_PROMPT
                + f"\n\nTimeline label: {chunk.timeline_label}\n"
                + f"session_index={chunk.session_index}, chunk_index={chunk.chunk_index}\n"
                + f"Source: {chunk.source_name}\n\n"
                + "Return ONLY a JSON object with keys: session_index, chunk_index, timeline_label, "
                + "decisions, metrics_and_thresholds, deleted_baggage, open_bugs, constraints_and_redlines.\n\n"
                + f"--- TRANSCRIPT CHUNK ---\n{chunk.text}\n--- END CHUNK ---"
            )
            raw = await _invoke_agy(prompt, config, agy_runner)
            return _parse_chunk_card_json(raw, chunk)

    cards = list(await asyncio.gather(*(_map_one(c) for c in chunks)))
    cards.sort(key=lambda c: (c.session_index, c.chunk_index))
    return cards, len(chunks)


async def agy_reduce(
    *,
    fact_cards: list[ChunkFactCard],
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, int]:
    """Run final Reduce arbitration through official `agy`."""
    prompt = (
        PURE_TEXT_PREAMBLE
        + REDUCE_SYSTEM_PROMPT
        + "\n\n"
        + build_reduce_prompt(
            fact_cards=fact_cards,
            atomic_facts=atomic_facts,
            tail_passthrough_text=tail_passthrough_text,
            max_bytes=int(getattr(config, "max_bytes", 15_360)),
        )
    )
    text = await _invoke_agy(prompt, config, agy_runner)
    return text, 1


async def agy_single_pass(
    *,
    full_history_text: str,
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, int]:
    """Run single-pass global timeline arbitration through official `agy` (<= 240K cleaned chars)."""
    prompt = build_agy_single_pass_prompt(
        full_history_text=full_history_text,
        atomic_facts=atomic_facts,
        tail_passthrough_text=tail_passthrough_text,
        max_bytes=int(getattr(config, "max_bytes", 15_360)),
    )
    text = await _invoke_agy(prompt, config, agy_runner)
    return text, 1
