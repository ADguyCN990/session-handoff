"""Tests for dual-source conversation exporter (SQLite Protobuf + JSONL) and backup verification."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from session_handoff.exporter import (
    ExportError,
    export_conversation,
    verify_backup,
)


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _encode_ld(field_num: int, data: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(data)) + data


def _make_user_step_payload(text: str, ts: str = "2026-12-20T10:00:00Z") -> bytes:
    # step_type 14: field 19 -> field 2 (text); plus field 1 with timestamp
    inner = _encode_ld(2, text.encode("utf-8"))
    return _encode_ld(1, ts.encode("utf-8")) + _encode_ld(19, inner)


def _make_assistant_step_payload(text: str, ts: str = "2026-12-20T10:01:00Z") -> bytes:
    # step_type 15: field 20 -> field 1 (text)
    inner = _encode_ld(1, text.encode("utf-8"))
    return _encode_ld(1, ts.encode("utf-8")) + _encode_ld(20, inner)


def _create_sqlite_conv(db_path: Path, steps: list[tuple[int, int, bytes]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE steps (idx TEXT, step_type INTEGER, step_payload BLOB)")
    for idx, stype, payload in steps:
        conn.execute(
            "INSERT INTO steps (idx, step_type, step_payload) VALUES (?, ?, ?)",
            (str(idx), stype, payload),
        )
    conn.commit()
    conn.close()


def _create_jsonl_conv(brain_dir: Path, conv_id: str, rows: list[dict]) -> None:
    log_path = brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_export_from_sqlite_protobuf_and_verify_backup(tmp_path: Path) -> None:
    conv_id = "11111111-1111-4111-8111-111111111111"
    conv_dir = tmp_path / "conversations"
    brain_dir = tmp_path / "brain"
    export_dir = tmp_path / "exports"

    _create_sqlite_conv(
        conv_dir / f"{conv_id}.db",
        [
            (1, 14, _make_user_step_payload("Implement payment retry with exponential backoff")),
            (2, 15, _make_assistant_step_payload("Done. Added backoff in src/pay/retry.py#L42.")),
        ],
    )

    receipt = export_conversation(
        conv_id,
        export_dir=export_dir,
        conversations_dir=conv_dir,
        brain_dir=brain_dir,
    )
    assert receipt.conv_id == conv_id
    assert receipt.message_count == 2
    assert receipt.source == "sqlite"
    assert receipt.filepath.exists()

    content = receipt.filepath.read_text(encoding="utf-8")
    assert "Implement payment retry" in content
    assert "src/pay/retry.py#L42" in content

    check = verify_backup(receipt.filepath)
    assert check.valid is True
    assert check.size_bytes > 0
    assert check.turn_count == 2


def test_export_prefers_jsonl_when_it_has_more_messages(tmp_path: Path) -> None:
    conv_id = "22222222-2222-4222-8222-222222222222"
    conv_dir = tmp_path / "conversations"
    brain_dir = tmp_path / "brain"
    export_dir = tmp_path / "exports"

    _create_sqlite_conv(
        conv_dir / f"{conv_id}.db",
        [(1, 14, _make_user_step_payload("Only one message in db"))],
    )
    _create_jsonl_conv(
        brain_dir,
        conv_id,
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-21T08:00:00Z",
                "content": "<USER_REQUEST>Switch cache backend to Redis</USER_REQUEST><ADDITIONAL_METADATA>noise</ADDITIONAL_METADATA>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2026-12-21T08:01:00Z",
                "content": "Switched cache to Redis on port 6379.",
            },
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-21T08:02:00Z",
                "content": "<USER_REQUEST>Actually revert to SQLite WAL mode</USER_REQUEST>",
            },
        ],
    )

    receipt = export_conversation(
        conv_id,
        export_dir=export_dir,
        conversations_dir=conv_dir,
        brain_dir=brain_dir,
    )
    assert receipt.source == "jsonl"
    assert receipt.message_count == 3
    text = receipt.filepath.read_text(encoding="utf-8")
    assert "Actually revert to SQLite WAL mode" in text
    assert "<ADDITIONAL_METADATA>" not in text


def test_export_raises_on_missing_or_empty_sources(tmp_path: Path) -> None:
    with pytest.raises(ExportError):
        export_conversation(
            "33333333-3333-4333-8333-333333333333",
            export_dir=tmp_path / "exports",
            conversations_dir=tmp_path / "conversations",
            brain_dir=tmp_path / "brain",
        )


def test_verify_backup_rejects_empty_and_turnless_files(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.md"
    empty_file.write_text("", encoding="utf-8")
    assert verify_backup(empty_file).valid is False

    turnless_file = tmp_path / "no_turns.md"
    turnless_file.write_text("---\ntitle: broken\n---\nNo messages here.\n", encoding="utf-8")
    assert verify_backup(turnless_file).valid is False

    missing_file = tmp_path / "does_not_exist.md"
    assert verify_backup(missing_file).valid is False


def test_export_is_idempotent_for_same_conv_id_and_preserves_distinct_collisions(tmp_path: Path) -> None:
    conv_id = "conv-dedupe-alpha"
    other_same_prefix = "conv-dedupe-beta"
    conv_dir = tmp_path / "conversations"
    brain_dir = tmp_path / "brain"
    export_dir = tmp_path / "exports"

    _create_sqlite_conv(
        conv_dir / f"{conv_id}.db",
        [
            (1, 14, _make_user_step_payload("Shared title for dedupe test")),
            (2, 15, _make_assistant_step_payload("First reply.")),
        ],
    )

    first = export_conversation(conv_id, export_dir=export_dir, conversations_dir=conv_dir, brain_dir=brain_dir)
    second = export_conversation(conv_id, export_dir=export_dir, conversations_dir=conv_dir, brain_dir=brain_dir)

    # Identical re-export reuses the exact same canonical file (no _1 duplicate)
    assert second.filepath == first.filepath
    assert len(list(export_dir.glob("*.md"))) == 1

    # Adding a new message updates the same canonical file in-place (still 1 file)
    (conv_dir / f"{conv_id}.db").unlink()
    _create_sqlite_conv(
        conv_dir / f"{conv_id}.db",
        [
            (1, 14, _make_user_step_payload("Shared title for dedupe test")),
            (2, 15, _make_assistant_step_payload("First reply.")),
            (3, 14, _make_user_step_payload("Follow-up turn")),
        ],
    )
    updated = export_conversation(conv_id, export_dir=export_dir, conversations_dir=conv_dir, brain_dir=brain_dir)
    assert updated.filepath == first.filepath
    assert updated.message_count == 3
    assert "Follow-up turn" in updated.filepath.read_text(encoding="utf-8")
    assert len(list(export_dir.glob("*.md"))) == 1

    # Re-exporting fewer messages never regresses a richer existing backup
    (conv_dir / f"{conv_id}.db").unlink()
    _create_sqlite_conv(
        conv_dir / f"{conv_id}.db",
        [
            (1, 14, _make_user_step_payload("Shared title for dedupe test")),
        ],
    )
    kept = export_conversation(conv_id, export_dir=export_dir, conversations_dir=conv_dir, brain_dir=brain_dir)
    assert kept.filepath == first.filepath
    assert kept.message_count == 3
    assert "Follow-up turn" in kept.filepath.read_text(encoding="utf-8")
    assert len(list(export_dir.glob("*.md"))) == 1

    # A DIFFERENT conv_id sharing the same 8-char prefix & title must NOT overwrite the first file
    _create_sqlite_conv(
        conv_dir / f"{other_same_prefix}.db",
        [
            (1, 14, _make_user_step_payload("Shared title for dedupe test")),
            (2, 15, _make_assistant_step_payload("Distinct conversation reply.")),
        ],
    )
    other = export_conversation(
        other_same_prefix,
        export_dir=export_dir,
        conversations_dir=conv_dir,
        brain_dir=brain_dir,
    )
    assert other.filepath != first.filepath
    assert other.filepath.name.endswith("_1.md")
    assert len(list(export_dir.glob("*.md"))) == 2
    assert "Follow-up turn" in first.filepath.read_text(encoding="utf-8")
    assert "Distinct conversation reply." in other.filepath.read_text(encoding="utf-8")
