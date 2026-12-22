"""Antigravity native quota provider using official `agy` CLI over UTF-8 stdin pipe."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any

from session_handoff.conversations_client import ConversationClient
from session_handoff.distill.models import AtomicFactIndex, ChunkFactCard, HistoryChunk
from session_handoff.distill.stage2_map import MAP_SYSTEM_PROMPT
from session_handoff.distill.stage3_reduce import REDUCE_SYSTEM_PROMPT, build_reduce_prompt
from session_handoff.proc_utils import windows_no_window_kwargs
from session_handoff.settings import find_agy_cli

AgyRunner = Callable[[str, Any], Awaitable[str | tuple[str, int, int]]]

PURE_TEXT_PREAMBLE = (
    "IMPORTANT: You are operating in pure text distillation mode. "
    "Do NOT call any tools, read local files, or execute commands. "
    "Rely solely on the transcript content provided below and output ONLY the requested result.\n\n"
)


class AgyCliError(RuntimeError):
    """Raised when the official `agy` CLI is missing, times out, or fails."""


@dataclass(frozen=True)
class AgyPromptResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    temp_conversation_id: str | None = None


def parse_agy_json_output(raw_stdout: str) -> AgyPromptResult:
    """Parse `agy --output-format json` envelope with graceful plain-text fallback."""
    stripped = raw_stdout.strip()
    if not stripped:
        raise AgyCliError("`agy` returned empty output.")

    # Try direct JSON object or last JSON line if stdout has preamble lines
    candidates = [stripped]
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    if len(lines) > 1 and lines[-1].startswith("{"):
        candidates.append(lines[-1])

    for cand in candidates:
        if not cand.startswith("{"):
            continue
        try:
            data = json.loads(cand)
        except ValueError:
            continue
        if isinstance(data, dict) and ("response" in data or "conversation_id" in data):
            status = str(data.get("status") or "SUCCESS").upper()
            if status not in ("SUCCESS", "OK", ""):
                err_msg = str(data.get("error") or data.get("message") or status)
                raise AgyCliError(f"`agy` returned status={status}: {err_msg[:300]}")
            resp_text = str(data.get("response") or "").strip()
            if not resp_text:
                raise AgyCliError("`agy` JSON envelope contained empty response.")
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            in_tok = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            temp_cid = str(data.get("conversation_id") or "").strip() or None
            return AgyPromptResult(
                text=resp_text,
                input_tokens=in_tok,
                output_tokens=out_tok,
                temp_conversation_id=temp_cid,
            )

    # Graceful plain-text fallback
    return AgyPromptResult(text=stripped)


def _cleanup_temp_headless_conversation(
    temp_cid: str | None,
    *,
    protected_ids: Collection[str] = (),
) -> bool:
    """Silently delete a temporary headless agy conversation; never blocks or touches business IDs."""
    if not temp_cid:
        return False
    self_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    protected = {str(x).strip() for x in protected_ids if str(x).strip()}
    if self_cid:
        protected.add(self_cid)
    if temp_cid in protected:
        return False

    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf:
        return False

    try:
        client = ConversationClient(ls_address=ls_addr, csrf_token=csrf, timeout=5.0)
        client.delete_conversation(temp_cid)
        return True
    except Exception:  # noqa: BLE001
        return False


async def run_agy_prompt(
    prompt: str,
    *,
    agy_model: str = "",
    agy_effort: str = "",
    timeout_sec: float = 180.0,
    protected_conv_ids: Collection[str] = (),
) -> AgyPromptResult:
    """Invoke official `agy` headlessly over UTF-8 stdin pipe (`--output-format json`, zero window flash)."""
    agy_bin = find_agy_cli()
    if not agy_bin:
        raise AgyCliError(
            "Official `agy` CLI was not found on PATH or standard install paths. "
            "Install Antigravity CLI, set AGY_CLI_PATH, or switch provider to 'external'."
        )

    # Note: In `agy` CLI, piping stdin with `--disable-slash-commands --output-format json`
    # enters headless print mode directly without passing prompt via argv (avoiding Windows 32KB limit).
    cmd = [agy_bin, "--disable-slash-commands", "--output-format", "json"]
    if agy_model.strip():
        cmd.extend(["--model", agy_model.strip()])
    effort_clean = agy_effort.strip().lower()
    if effort_clean and effort_clean != "default":
        cmd.extend(["--effort", effort_clean])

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
        **windows_no_window_kwargs(detached=False),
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

    parsed = parse_agy_json_output(stdout_text)
    if parsed.temp_conversation_id:
        await asyncio.to_thread(
            _cleanup_temp_headless_conversation,
            parsed.temp_conversation_id,
            protected_ids=protected_conv_ids,
        )
    return parsed


async def _invoke_agy(prompt: str, config: Any, agy_runner: AgyRunner | None) -> tuple[str, int, int]:
    if agy_runner is not None:
        raw = await agy_runner(prompt, config)
        if isinstance(raw, tuple):
            return str(raw[0]), int(raw[1]), int(raw[2])
        return str(raw), 0, 0
    res = await run_agy_prompt(
        prompt,
        agy_model=getattr(config, "agy_model", ""),
        agy_effort=getattr(config, "agy_effort", ""),
        timeout_sec=float(getattr(config, "timeout_sec", 180.0)),
        protected_conv_ids=getattr(config, "protected_conv_ids", ()),
    )
    return res.text, res.input_tokens, res.output_tokens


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
) -> tuple[list[ChunkFactCard], int, int, int]:
    """Map large (~120K char) chunks via official `agy` with bounded concurrency."""
    if not chunks:
        return [], 0, 0, 0

    sem = asyncio.Semaphore(2)

    async def _map_one(chunk: HistoryChunk) -> tuple[ChunkFactCard, int, int]:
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
            raw, p_tok, c_tok = await _invoke_agy(prompt, config, agy_runner)
            return _parse_chunk_card_json(raw, chunk), p_tok, c_tok

    results = list(await asyncio.gather(*(_map_one(c) for c in chunks)))
    cards = [r[0] for r in results]
    total_p = sum(r[1] for r in results)
    total_c = sum(r[2] for r in results)
    cards.sort(key=lambda c: (c.session_index, c.chunk_index))
    return cards, total_p, total_c, len(chunks)


async def agy_reduce(
    *,
    fact_cards: list[ChunkFactCard],
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, int, int, int]:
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
    text, p_tok, c_tok = await _invoke_agy(prompt, config, agy_runner)
    return text, p_tok, c_tok, 1


async def agy_single_pass(
    *,
    full_history_text: str,
    atomic_facts: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    agy_runner: AgyRunner | None = None,
) -> tuple[str, int, int, int]:
    """Run single-pass global timeline arbitration through official `agy` (<= 240K cleaned chars)."""
    prompt = build_agy_single_pass_prompt(
        full_history_text=full_history_text,
        atomic_facts=atomic_facts,
        tail_passthrough_text=tail_passthrough_text,
        max_bytes=int(getattr(config, "max_bytes", 15_360)),
    )
    text, p_tok, c_tok = await _invoke_agy(prompt, config, agy_runner)
    return text, p_tok, c_tok, 1
