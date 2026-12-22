"""Stage 1: Deterministic noise reduction, atomic fact indexing, and tail pass-through."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from session_handoff.distill.models import AtomicFactIndex, HistoryChunk, Stage1Result

_SYSTEM_NOISE_PATTERNS = (
    re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.DOTALL),
    re.compile(r"<SYSTEM_MESSAGE>.*?</SYSTEM_MESSAGE>", re.DOTALL),
    re.compile(r"<EPHEMERAL_MESSAGE>.*?</EPHEMERAL_MESSAGE>", re.DOTALL),
    re.compile(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", re.DOTALL),
)

_FENCED_BLOCK_RE = re.compile(r"(```[^\n]*\n)(.*?)(\n```)", re.DOTALL)

# Atomic fact regexes
_FILE_ANCHOR_RE = re.compile(
    r"(?<![\w/\\.-])"
    r"((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|c|cpp|h|hpp|md|json|yaml|yml|toml|sql|sh|ps1|svg|html|css)"
    r"(?:#L\d+(?:-L?\d+)?|:\d+(?:-\d+)?)?)"
)
_PORT_RE = re.compile(
    r"(?:\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):(\d{2,5})\b|"
    r"(?:port|端口)\s*[=:：]?\s*`?:?(\d{2,5})(?!\.\d)`?\b|"
    r"`(:\d{4,5})`)",
    re.IGNORECASE,
)
_COMMIT_RE = re.compile(
    r"(?:\b(?:commit|sha|rev|hash)|提交)\s*[=:：#]?\s*`?([0-9a-f]{7,40})`?",
    re.IGNORECASE,
)
_ENV_ASSIGN_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,}=[^\s`,;)\"']+)")
_CLI_FLAG_RE = re.compile(r"(?<!\w)(--[a-z][a-z0-9-]{2,})(?!\w)")


def _fold_fenced_block(match: re.Match[str], max_lines: int = 45, max_chars: int = 2200) -> str:
    opener, body, closer = match.group(1), match.group(2), match.group(3)
    lines = body.splitlines()
    if len(lines) <= max_lines and len(body) <= max_chars:
        return match.group(0)
    head = "\n".join(lines[:12])
    tail = "\n".join(lines[-8:])
    omitted = max(0, len(lines) - 20)
    return f"{opener}{head}\n... [collapsed {omitted} lines of tool/code output] ...\n{tail}{closer}"


def _deduplicate_paragraphs(text: str, min_chars: int = 320) -> str:
    paragraphs = re.split(r"(\n\s*\n)", text)
    seen: set[str] = set()
    out: list[str] = []
    for part in paragraphs:
        if not part.strip() or part.startswith("\n"):
            out.append(part)
            continue
        normalized = re.sub(r"\s+", " ", part.strip())
        if len(normalized) >= min_chars:
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
            if digest in seen:
                out.append("[duplicate block omitted; see earlier occurrence]")
                continue
            seen.add(digest)
        out.append(part)
    return "".join(out)


def strip_noise(text: str) -> str:
    """Deterministically strip wrapper tags, collapse huge code/tool logs, and fold duplicate pastes."""
    cleaned = text
    for pattern in _SYSTEM_NOISE_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    cleaned = _FENCED_BLOCK_RE.sub(_fold_fenced_block, cleaned)
    cleaned = _deduplicate_paragraphs(cleaned)
    cleaned = re.sub(r"\n{4,}", "\n\n\n", cleaned)
    return cleaned.strip()


def _append_unique(items: list[str], seen: set[str], value: str) -> None:
    if value and value not in seen:
        seen.add(value)
        items.append(value)


def extract_atomic_facts(text: str) -> AtomicFactIndex:
    """Chronologically extract high-risk literal anchors from cleaned text."""
    file_anchors: list[str] = []
    seen_files: set[str] = set()
    for m in _FILE_ANCHOR_RE.finditer(text):
        _append_unique(file_anchors, seen_files, m.group(1))

    ports: list[str] = []
    seen_ports: set[str] = set()
    for m in _PORT_RE.finditer(text):
        port_num = m.group(1) or m.group(2) or (m.group(3).lstrip(":") if m.group(3) else "")
        if port_num and port_num.isdigit():
            val = int(port_num)
            if 80 <= val <= 65535:
                _append_unique(ports, seen_ports, f":{val}")

    commits: list[str] = []
    seen_commits: set[str] = set()
    for m in _COMMIT_RE.finditer(text):
        sha = m.group(1).lower()
        # Exclude pure decimal strings or hex words without digits/letters mix if 7 chars
        if not sha.isdigit():
            _append_unique(commits, seen_commits, sha)

    env_and_params: list[str] = []
    seen_envs: set[str] = set()
    for m in _ENV_ASSIGN_RE.finditer(text):
        _append_unique(env_and_params, seen_envs, m.group(1))

    cli_flags: list[str] = []
    seen_flags: set[str] = set()
    for m in _CLI_FLAG_RE.finditer(text):
        _append_unique(cli_flags, seen_flags, m.group(1))

    return AtomicFactIndex(
        file_anchors=file_anchors,
        ports=ports,
        commits=commits,
        env_and_params=env_and_params,
        cli_flags=cli_flags,
    )


def split_tail_passthrough(text: str, tail_passthrough_bytes: int = 28_000) -> tuple[str, str]:
    """Split a session into (head_for_map, verbatim_tail_passthrough) strictly <= tail_passthrough_bytes."""
    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) <= tail_passthrough_bytes:
        return "", text

    # Prefer turn boundaries; fall back to paragraph boundaries if the last turn alone exceeds budget
    segments = re.split(r"(?=\n###\s+(?:👤|🤖))", text)
    if len(segments) <= 1 or len(segments[-1].encode("utf-8")) > tail_passthrough_bytes:
        segments = re.split(r"(\n\s*\n)", text)

    tail_parts: list[str] = []
    tail_bytes = 0
    split_idx = len(segments)

    for i in range(len(segments) - 1, -1, -1):
        seg = segments[i]
        seg_bytes = len(seg.encode("utf-8"))
        if tail_bytes + seg_bytes > tail_passthrough_bytes:
            break
        tail_parts.append(seg)
        tail_bytes += seg_bytes
        split_idx = i

    tail_parts.reverse()
    head = "".join(segments[:split_idx]).strip()
    tail = "".join(tail_parts).strip()

    # Safety fallback if a single indivisible paragraph exceeds tail_passthrough_bytes
    if not tail:
        tail = raw_bytes[-tail_passthrough_bytes:].decode("utf-8", errors="ignore").strip()
        head = raw_bytes[:-tail_passthrough_bytes].decode("utf-8", errors="ignore").strip()

    return head, tail


def _chunk_text(
    text: str,
    *,
    session_index: int,
    source_name: str,
    chunk_target_chars: int = 14_000,
) -> list[HistoryChunk]:
    if not text.strip():
        return []

    paragraphs = re.split(r"(\n\s*\n)", text)
    chunks: list[HistoryChunk] = []
    buf: list[str] = []
    buf_len = 0

    def flush() -> None:
        nonlocal buf, buf_len
        body = "".join(buf).strip()
        if body:
            c_idx = len(chunks) + 1
            chunks.append(
                HistoryChunk(
                    session_index=session_index,
                    chunk_index=c_idx,
                    timeline_label=f"[Session #{session_index} / Chunk #{c_idx}]",
                    source_name=source_name,
                    text=body,
                )
            )
        buf = []
        buf_len = 0

    for part in paragraphs:
        if buf and buf_len + len(part) > chunk_target_chars:
            flush()
        buf.append(part)
        buf_len += len(part)
    flush()
    return chunks


def preprocess_sessions(
    sessions: Sequence[tuple[str, str]],
    *,
    tail_passthrough_bytes: int = 28_000,
    chunk_target_chars: int = 14_000,
) -> Stage1Result:
    """Run Stage 1 across chronologically ordered (name, markdown_text) sessions."""
    if not sessions:
        raise ValueError("At least one input session is required for distillation.")

    total_input_bytes = sum(len(content.encode("utf-8")) for _, content in sessions)
    cleaned_sessions: list[tuple[str, str]] = [(name, strip_noise(content)) for name, content in sessions]
    cleaned_total_bytes = sum(len(content.encode("utf-8")) for _, content in cleaned_sessions)

    all_cleaned = "\n\n".join(content for _, content in cleaned_sessions)
    atomic_facts = extract_atomic_facts(all_cleaned)

    history_chunks: list[HistoryChunk] = []
    last_idx = len(cleaned_sessions) - 1

    for idx, (name, cleaned) in enumerate(cleaned_sessions):
        session_num = idx + 1
        if idx < last_idx:
            history_chunks.extend(
                _chunk_text(
                    cleaned,
                    session_index=session_num,
                    source_name=name,
                    chunk_target_chars=chunk_target_chars,
                )
            )
        else:
            head_text, tail_text = split_tail_passthrough(
                cleaned, tail_passthrough_bytes=tail_passthrough_bytes
            )
            if head_text:
                history_chunks.extend(
                    _chunk_text(
                        head_text,
                        session_index=session_num,
                        source_name=name,
                        chunk_target_chars=chunk_target_chars,
                    )
                )
            tail_entities = extract_atomic_facts(tail_text)

    return Stage1Result(
        total_input_bytes=total_input_bytes,
        cleaned_total_bytes=cleaned_total_bytes,
        atomic_facts=atomic_facts,
        tail_passthrough_text=tail_text,
        tail_entities=tail_entities,
        history_chunks=history_chunks,
        session_count=len(cleaned_sessions),
    )
