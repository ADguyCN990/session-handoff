"""Stage 4: Code-level provenance coverage verification and UTF-8 byte ceiling guard."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from openai import AsyncOpenAI

from session_handoff.distill.models import AtomicFactIndex

SupplementRunner = Callable[[str, str, Any], Awaitable[tuple[str, int, int]]]

SUPPLEMENT_SYSTEM_PROMPT = (
    "You are verifying a HANDOFF.md draft against the latest tail conversation. "
    "Some critical literal anchors (source file paths/line numbers, ports, or commit SHAs) "
    "were omitted from the draft. Output ONLY concise Markdown bullet points capturing the "
    "exact meaning and context of each missing anchor from the tail transcript. "
    "Preserve every missing literal verbatim."
)


def find_missing_tail_entities(handoff_md: str, tail_entities: AtomicFactIndex) -> list[str]:
    """Return critical tail anchors (files, ports, commits) missing from handoff_md."""
    lower_doc = handoff_md.lower()
    missing: list[str] = []

    for anchor in tail_entities.file_anchors:
        if anchor.lower() not in lower_doc:
            missing.append(anchor)

    for port in tail_entities.ports:
        port_digits = port.lstrip(":")
        if f":{port_digits}" not in handoff_md and f"port {port_digits}" not in lower_doc:
            missing.append(port)

    for sha in tail_entities.commits:
        if sha.lower() not in lower_doc:
            missing.append(sha)

    return missing


async def _default_supplement_call(prompt: str, model_name: str, config: Any) -> tuple[str, int, int]:
    client = AsyncOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        timeout=getattr(config, "timeout_sec", 60.0),
    )
    try:
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": SUPPLEMENT_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        )
    finally:
        await client.close()

    content = (resp.choices[0].message.content or "").strip()
    usage = resp.usage
    p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    return content, p_tok, c_tok


async def verify_and_supplement_provenance(
    handoff_md: str,
    *,
    tail_entities: AtomicFactIndex,
    tail_passthrough_text: str,
    config: Any,
    supplement_runner: SupplementRunner | None = None,
) -> tuple[str, bool, list[str], int, int, int]:
    """Verify tail entity coverage; run at most 1 targeted supplementation call + deterministic safety net."""
    missing_before = find_missing_tail_entities(handoff_md, tail_entities)
    if not missing_before:
        return handoff_md, False, [], 0, 0, 0

    runner = supplement_runner or _default_supplement_call
    prompt = (
        "The following critical anchors from the final session tail were missing from HANDOFF.md:\n"
        + "\n".join(f"- `{item}`" for item in missing_before)
        + "\n\nTail transcript excerpt:\n"
        + tail_passthrough_text[-12_000:]
    )

    p_tok = 0
    c_tok = 0
    calls = 0
    updated = handoff_md.rstrip()

    try:
        addendum, p_tok, c_tok = await runner(prompt, config.map_model, config)
        calls = 1
        if addendum.strip():
            updated = f"{updated}\n\n## 🔎 末轮关键锚点补录\n\n{addendum.strip()}\n"
    except Exception:  # noqa: BLE001
        # Fall through to deterministic provenance guarantee
        pass

    missing_after = find_missing_tail_entities(updated, tail_entities)
    if missing_after:
        det_lines = "\n".join(f"- `{item}`" for item in missing_after)
        if "## 🔎 末轮关键锚点补录" in updated:
            updated = f"{updated.rstrip()}\n{det_lines}\n"
        else:
            updated = f"{updated.rstrip()}\n\n## 🔎 末轮关键锚点补录\n\n{det_lines}\n"
        missing_after = find_missing_tail_entities(updated, tail_entities)

    return updated, True, missing_after, p_tok, c_tok, calls


def _utf8_truncate(text: str, max_bytes: int, suffix: str = "\n\n[truncated to fit byte budget]\n") -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    if max_bytes <= len(suffix_bytes):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(suffix_bytes)
    trimmed = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return trimmed + suffix


def _section_priority(heading: str) -> int:
    """Higher number = higher preservation priority during section-aware compaction."""
    low = heading.lower()
    if "墓碑" in heading or "tombstone" in low or "废案" in heading:
        return 100
    if "未修 bug" in low or "bug" in low or "源码锚点" in heading:
        return 95
    if "末轮关键锚点补录" in heading or "provenance" in low:
        return 90
    if "关键参数" in heading or "红线" in heading or "端口" in heading:
        return 80
    if "硬阈值" in heading or "避坑" in heading:
        return 75
    if "下一步" in heading or "最新进度" in heading:
        return 70
    return 40


def enforce_utf8_byte_budget(handoff_md: str, *, max_bytes: int = 15_360) -> str:
    """Enforce strict UTF-8 byte ceiling <= max_bytes while protecting tombstone and bug sections."""
    if len(handoff_md.encode("utf-8")) <= max_bytes:
        return handoff_md

    # Split into header + ## sections
    parts = re.split(r"(?m)(?=^##\s+)", handoff_md)
    if len(parts) <= 1:
        return _utf8_truncate(handoff_md, max_bytes)

    sections: list[dict[str, Any]] = []
    for idx, part in enumerate(parts):
        first_line = part.splitlines()[0] if part.splitlines() else ""
        prio = 60 if idx == 0 else _section_priority(first_line)
        sections.append({"index": idx, "text": part, "priority": prio})

    def current_bytes() -> int:
        return len("".join(s["text"] for s in sections).encode("utf-8"))

    # Iteratively trim lowest-priority sections from their tail lines first
    trim_order = sorted(range(len(sections)), key=lambda i: sections[i]["priority"])
    for sec_idx in trim_order:
        if current_bytes() <= max_bytes:
            break
        sec = sections[sec_idx]
        lines = sec["text"].splitlines()
        if len(lines) <= 2:
            continue
        heading_line = lines[0]
        body_lines = lines[1:]
        marker_reserve = 80
        excess = current_bytes() - max_bytes + marker_reserve
        # Trim body lines from the bottom until excess covered or only 2 lines remain
        removed = 0
        while len(body_lines) > 2 and excess > 0:
            popped = body_lines.pop()
            removed += 1
            excess -= len((popped + "\n").encode("utf-8"))
        if removed > 0:
            body_lines.append(f"... [{removed} verbose lines compacted to fit {max_bytes}B budget]")
            sec["text"] = "\n".join([heading_line, *body_lines]) + "\n\n"

    combined = "".join(s["text"] for s in sections)
    if len(combined.encode("utf-8")) <= max_bytes:
        return combined

    return _utf8_truncate(combined, max_bytes)
