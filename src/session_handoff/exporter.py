"""Dual-source Antigravity conversation exporter (SQLite Protobuf + JSONL) and backup verifier."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ExportError(RuntimeError):
    """Raised when a conversation cannot be exported from either SQLite or JSONL."""


@dataclass(frozen=True)
class ExportReceipt:
    conv_id: str
    filepath: Path
    title: str
    created_at: str
    message_count: int
    size_bytes: int
    source: str  # "sqlite" or "jsonl"


@dataclass(frozen=True)
class BackupVerification:
    path: Path
    valid: bool
    size_bytes: int
    turn_count: int
    reason: str = ""


_TURN_HEADING_RE = re.compile(r"^###\s+(?:👤\s+User|🤖\s+(?:Assistant|Antigravity))\b", re.MULTILINE)
_ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_FRONTMATTER_CONV_ID_RE = re.compile(r'^conversation_id:\s*"([^"]+)"\s*$', re.MULTILINE)
_FRONTMATTER_MSG_COUNT_RE = re.compile(r"^message_count:\s*(\d+)\s*$", re.MULTILINE)


def _read_exported_conv_meta(path: Path) -> tuple[str, int] | None:
    """Read (conversation_id, message_count) from YAML frontmatter of an exported Markdown file."""
    if not path.exists() or not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    end_idx = head.find("\n---", 3)
    front = head[:end_idx] if end_idx != -1 else head
    m_id = _FRONTMATTER_CONV_ID_RE.search(front)
    if not m_id:
        return None
    m_cnt = _FRONTMATTER_MSG_COUNT_RE.search(front)
    count = int(m_cnt.group(1)) if m_cnt else 0
    return m_id.group(1), count


def _find_existing_export(
    export_dir: Path,
    conv_id: str,
    short_id: str,
    preferred: Path,
) -> tuple[Path, int] | None:
    """Locate an existing canonical backup file for the exact conversation_id in export_dir."""
    candidates: list[Path] = []
    if preferred.exists():
        candidates.append(preferred)
    if export_dir.exists():
        for p in sorted(export_dir.glob(f"*_{short_id}*.md"), key=lambda x: (len(x.name), x.name)):
            if p != preferred:
                candidates.append(p)
    for cand in candidates:
        meta = _read_exported_conv_meta(cand)
        if meta and meta[0] == conv_id:
            return cand, meta[1]
    return None


def _write_text_atomic(filepath: Path, content: str) -> None:
    tmp_path = filepath.parent / f".{filepath.name}.{os.getpid()}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, filepath)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def default_conversations_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "conversations"


def default_brain_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "brain"


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len] if cleaned else "Untitled"


def clean_title_string(raw: str) -> str:
    if not raw:
        return ""
    s = re.sub(r"^[^\w\u4e00-\u9fa5]+", "", raw).strip()
    s = re.sub(r"[^\w\u4e00-\u9fa5]+$", "", s).strip()
    return s


def decode_varint(buffer: bytes, offset: int) -> tuple[int, int]:
    result = 0
    shift = 0
    buf_len = len(buffer)
    while offset < buf_len:
        byte = buffer[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if not (byte & 0x80):
            break
        if shift > 70:
            break
    return result, offset


def parse_protobuf(buffer: bytes, offset: int = 0, limit: int | None = None) -> dict[int, list[Any]]:
    if limit is None:
        limit = len(buffer)
    fields: dict[int, list[Any]] = {}
    while offset < limit:
        tag_wire, offset = decode_varint(buffer, offset)
        if offset > limit or tag_wire == 0:
            break
        wire_type = tag_wire & 0x07
        field_number = tag_wire >> 3

        if wire_type == 0:
            val, offset = decode_varint(buffer, offset)
            fields.setdefault(field_number, []).append(val)
        elif wire_type == 1:
            offset += 8
        elif wire_type == 2:
            length, offset = decode_varint(buffer, offset)
            if length < 0 or offset + length > limit:
                break
            val_bytes = buffer[offset : offset + length]
            offset += length
            fields.setdefault(field_number, []).append(val_bytes)
        elif wire_type == 5:
            offset += 4
        else:
            break
    return fields


def _extract_step_text(payload_bytes: bytes, step_type: int) -> str | None:
    fields = parse_protobuf(payload_bytes)
    try:
        if step_type == 14 and 19 in fields:
            for f19 in fields[19]:
                if not isinstance(f19, (bytes, bytearray)):
                    continue
                sub = parse_protobuf(f19)
                if 2 in sub and isinstance(sub[2][0], (bytes, bytearray)):
                    text = sub[2][0].decode("utf-8", errors="ignore").strip()
                    if text:
                        return text
                if 3 in sub and isinstance(sub[3][0], (bytes, bytearray)):
                    sub3 = parse_protobuf(sub[3][0])
                    if 1 in sub3 and isinstance(sub3[1][0], (bytes, bytearray)):
                        text = sub3[1][0].decode("utf-8", errors="ignore").strip()
                        if text:
                            return text
        elif step_type == 15 and 20 in fields:
            for f20 in fields[20]:
                if not isinstance(f20, (bytes, bytearray)):
                    continue
                sub = parse_protobuf(f20)
                text = ""
                if 1 in sub and isinstance(sub[1][0], (bytes, bytearray)):
                    text = sub[1][0].decode("utf-8", errors="ignore")
                elif 8 in sub and isinstance(sub[8][0], (bytes, bytearray)):
                    text = sub[8][0].decode("utf-8", errors="ignore")
                if text.strip():
                    return text.strip()
    except Exception:  # noqa: BLE001
        return None
    return None


def extract_messages_from_db(db_path: Path) -> tuple[list[dict[str, str]], str | None]:
    if not db_path.exists():
        return [], None

    rows: list[tuple[Any, Any, Any]] = []
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        cursor = conn.cursor()
        cursor.execute("SELECT idx, step_type, step_payload FROM steps ORDER BY CAST(idx AS INTEGER) ASC")
        rows = cursor.fetchall()
    except sqlite3.Error:
        return [], None
    finally:
        if conn is not None:
            conn.close()

    messages: list[dict[str, str]] = []
    earliest_ts: str | None = None

    for _idx, stype_raw, payload in rows:
        if not payload or not isinstance(payload, (bytes, bytearray)):
            continue
        try:
            stype = int(stype_raw)
        except (TypeError, ValueError):
            continue

        decoded_scan = payload.decode("utf-8", errors="ignore")
        ts_match = _ISO_TS_RE.search(decoded_scan)
        ts = ts_match.group(0) if ts_match else ""
        if ts and not earliest_ts:
            earliest_ts = ts

        if stype == 14:
            user_txt = _extract_step_text(bytes(payload), 14)
            if user_txt and (not messages or messages[-1]["content"] != user_txt):
                messages.append({"role": "User", "timestamp": ts, "content": user_txt})
        elif stype == 15:
            asst_txt = _extract_step_text(bytes(payload), 15)
            if asst_txt and (not messages or messages[-1]["content"] != asst_txt):
                messages.append({"role": "Assistant", "timestamp": ts, "content": asst_txt})

    return messages, earliest_ts


def _parse_user_request_text(raw_str: str) -> str:
    if not raw_str:
        return ""
    match = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw_str, re.DOTALL)
    if match:
        return match.group(1).strip()
    cleaned = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", "", raw_str, flags=re.DOTALL)
    cleaned = re.sub(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", "", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"<EPHEMERAL_MESSAGE>.*?</EPHEMERAL_MESSAGE>", "", cleaned, flags=re.DOTALL)
    return cleaned.strip()


def extract_messages_from_jsonl(log_path: Path) -> tuple[list[dict[str, str]], str | None]:
    if not log_path.exists():
        return [], None

    messages: list[dict[str, str]] = []
    earliest_ts: str | None = None

    try:
        with log_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                tp = data.get("type")
                src = data.get("source")
                ts = str(data.get("created_at") or "")
                if ts and not earliest_ts:
                    earliest_ts = ts

                if tp == "USER_INPUT" and src == "USER_EXPLICIT":
                    req = _parse_user_request_text(str(data.get("content") or ""))
                    if req:
                        messages.append({"role": "User", "timestamp": ts, "content": req})
                elif tp == "PLANNER_RESPONSE" and src == "MODEL":
                    resp = str(data.get("content") or "").strip()
                    if resp:
                        messages.append({"role": "Assistant", "timestamp": ts, "content": resp})
    except OSError:
        return [], None

    return messages, earliest_ts


def verify_backup(path: Path) -> BackupVerification:
    """Fail-closed verification that a backup Markdown file exists, is non-empty, and has valid turns."""
    if not path.exists() or not path.is_file():
        return BackupVerification(path=path, valid=False, size_bytes=0, turn_count=0, reason="file_missing")
    size = path.stat().st_size
    if size <= 0:
        return BackupVerification(path=path, valid=False, size_bytes=0, turn_count=0, reason="file_empty")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return BackupVerification(path=path, valid=False, size_bytes=size, turn_count=0, reason=str(exc))

    turns = len(_TURN_HEADING_RE.findall(text))
    if turns < 1:
        return BackupVerification(
            path=path,
            valid=False,
            size_bytes=size,
            turn_count=0,
            reason="no_valid_turns",
        )
    return BackupVerification(path=path, valid=True, size_bytes=size, turn_count=turns)


def export_conversation(
    conv_id: str,
    *,
    export_dir: Path,
    conversations_dir: Path | None = None,
    brain_dir: Path | None = None,
) -> ExportReceipt:
    """Export a conversation from SQLite or JSONL (choosing whichever has more messages) to Markdown."""
    conv_root = conversations_dir or default_conversations_dir()
    brain_root = brain_dir or default_brain_dir()

    db_path = conv_root / f"{conv_id}.db"
    jsonl_path = brain_root / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"

    db_msgs, db_ts = extract_messages_from_db(db_path)
    jsonl_msgs, jsonl_ts = extract_messages_from_jsonl(jsonl_path)

    if len(db_msgs) >= len(jsonl_msgs):
        final_msgs = db_msgs
        final_ts = db_ts or jsonl_ts or ""
        source = "sqlite"
    else:
        final_msgs = jsonl_msgs
        final_ts = jsonl_ts or db_ts or ""
        source = "jsonl"

    if not final_msgs:
        raise ExportError(
            f"Conversation '{conv_id}' has no exportable messages in '{db_path}' or '{jsonl_path}'."
        )

    first_user = next((m["content"] for m in final_msgs if m["role"] == "User"), "Untitled")
    raw_title = clean_title_string(first_user.splitlines()[0])[:60]
    safe_title = sanitize_filename(raw_title or "Untitled", max_len=60)
    date_str = final_ts[:10] if len(final_ts) >= 10 else "Unknown_Date"
    short_id = sanitize_filename(conv_id[:8], max_len=16)

    export_dir.mkdir(parents=True, exist_ok=True)
    preferred_path = export_dir / f"{date_str}_{safe_title}_{short_id}.md"
    existing_match = _find_existing_export(export_dir, conv_id, short_id, preferred_path)

    lines = [
        "---",
        f'conversation_id: "{conv_id}"',
        f'created_at: "{final_ts}"',
        f"message_count: {len(final_msgs)}",
        f'source: "{source}"',
        f'title: "{safe_title}"',
        "---",
        "",
        f"# {safe_title}",
        "",
        f"- **Conversation ID**: `{conv_id}`",
        f"- **Earliest Record Date**: `{final_ts}`",
        f"- **Total Exported Messages**: {len(final_msgs)}",
        "",
        "---",
        "",
    ]

    for msg in final_msgs:
        emoji = "👤" if msg["role"] == "User" else "🤖"
        ts_disp = msg["timestamp"].replace("T", " ").replace("Z", "") if msg["timestamp"] else ""
        lines.append(f"### {emoji} {msg['role']} ({ts_disp})")
        lines.append("")
        lines.append(msg["content"])
        lines.append("")
        lines.append("---")
        lines.append("")

    content = "\n".join(lines)

    if existing_match is not None:
        existing_path, existing_msg_count = existing_match
        existing_check = verify_backup(existing_path)
        if existing_check.valid and existing_msg_count > len(final_msgs):
            return ExportReceipt(
                conv_id=conv_id,
                filepath=existing_path,
                title=safe_title,
                created_at=final_ts,
                message_count=existing_msg_count,
                size_bytes=existing_check.size_bytes,
                source=source,
            )
        if existing_check.valid:
            try:
                if existing_path.read_bytes() == content.encode("utf-8"):
                    return ExportReceipt(
                        conv_id=conv_id,
                        filepath=existing_path,
                        title=safe_title,
                        created_at=final_ts,
                        message_count=len(final_msgs),
                        size_bytes=existing_check.size_bytes,
                        source=source,
                    )
            except OSError:
                pass
        filepath = existing_path
    else:
        filepath = preferred_path
        counter = 1
        while filepath.exists():
            filepath = export_dir / f"{date_str}_{safe_title}_{short_id}_{counter}.md"
            counter += 1

    _write_text_atomic(filepath, content)

    verification = verify_backup(filepath)
    if not verification.valid:
        raise ExportError(f"Exported backup failed verification ({verification.reason}): {filepath}")

    return ExportReceipt(
        conv_id=conv_id,
        filepath=filepath,
        title=safe_title,
        created_at=final_ts,
        message_count=len(final_msgs),
        size_bytes=verification.size_bytes,
        source=source,
    )
