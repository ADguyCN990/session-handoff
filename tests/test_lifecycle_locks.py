"""Tests for Connect ConversationService client and 4-layer deletion safety locks."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from session_handoff.lifecycle import LifecycleOptions, run_lifecycle, run_reap_self


class MockConversationServer:
    """Real localhost HTTP mock implementing /product.v1.ConversationService/*."""

    def __init__(self) -> None:
        self.conversations: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.fail_create: bool = False
        self.create_return_empty_id: bool = False
        self.created_counter: int = 0
        self._lock = threading.Lock()

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                body = json.loads(raw.decode("utf-8"))
                method = self.path.rsplit("/", 1)[-1]
                hdrs = {k.lower(): v for k, v in self.headers.items()}

                with outer._lock:
                    outer.calls.append((method, body, hdrs))

                    if method == "GetConversation":
                        cid = body.get("conversationId", "")
                        conv = outer.conversations.get(cid)
                        if not conv:
                            self._send(404, {"code": "not_found", "message": f"{cid} not found"})
                            return
                        self._send(200, conv)
                        return

                    if method == "CreateConversation":
                        if outer.fail_create:
                            self._send(500, {"code": "internal", "message": "create failed"})
                            return
                        outer.created_counter += 1
                        new_id = "" if outer.create_return_empty_id else f"new-conv-{outer.created_counter}"
                        conv = {
                            "id": new_id,
                            "metadata": {"projectId": body.get("projectId", "")},
                            "annotations": {"title": body.get("title", "")},
                            "state": {"runState": "RUN_STATE_RUNNING"},
                        }
                        if new_id:
                            outer.conversations[new_id] = conv
                        self._send(200, {"conversation": conv})
                        return

                    if method == "UpdateConversation":
                        cid = body.get("conversationId", "")
                        conv = outer.conversations.get(cid)
                        if not conv:
                            self._send(404, {"code": "not_found"})
                            return
                        conv.setdefault("annotations", {}).update(body.get("annotations", {}))
                        self._send(200, conv)
                        return

                    if method == "DeleteConversation":
                        cid = body.get("conversationId", "")
                        outer.conversations.pop(cid, None)
                        self._send(200, {})
                        return

                    self._send(404, {"code": "unimplemented"})

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.address = f"{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def calls_for(self, method: str) -> list[dict[str, Any]]:
        with self._lock:
            return [body for m, body, _ in self.calls if m == method]


def _seed_jsonl(brain_dir: Path, conv_id: str, text: str = "Hello world") -> None:
    log_path = brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "created_at": "2026-12-20T10:00:00Z",
            "content": f"<USER_REQUEST>{text}</USER_REQUEST>",
        },
        {
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "created_at": "2026-12-20T10:01:00Z",
            "content": "Acknowledged.",
        },
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


@pytest.fixture()
def mock_srv():
    srv = MockConversationServer()
    yield srv
    srv.close()


def test_lock1_fail_closed_backup_blocks_delete_when_source_missing(
    mock_srv: MockConversationServer, tmp_path: Path
) -> None:
    conv_id = "conv-missing-backup"
    mock_srv.conversations[conv_id] = {
        "id": conv_id,
        "annotations": {"pinned": False, "starred": False},
        "state": {"runState": "RUN_STATE_IDLE"},
    }
    handoff_file = tmp_path / "HANDOFF.md"
    handoff_file.write_text("# Session Handoff\n", encoding="utf-8")

    result = run_lifecycle(
        LifecycleOptions(
            conv_ids=[conv_id],
            export_dir=tmp_path / "exports",
            prepared_handoff=handoff_file,
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-1",
            conversations_dir=tmp_path / "convs",
            brain_dir=tmp_path / "brain",
        )
    )
    assert result.ok is False
    assert mock_srv.calls_for("DeleteConversation") == []


def test_lock2_and_lock3_protect_running_cancelling_pinned_and_starred(
    mock_srv: MockConversationServer, tmp_path: Path
) -> None:
    brain_dir = tmp_path / "brain"
    convs = {
        "c-idle": {"annotations": {"pinned": False, "starred": False}, "state": {"runState": "RUN_STATE_IDLE"}},
        "c-running": {"annotations": {"pinned": False, "starred": False}, "state": {"runState": "RUN_STATE_RUNNING"}},
        "c-cancelling": {"annotations": {"pinned": False, "starred": False}, "state": {"runState": "RUN_STATE_CANCELLING"}},
        "c-pinned": {"annotations": {"pinned": True, "starred": False}, "state": {"runState": "RUN_STATE_IDLE"}},
        "c-starred": {"annotations": {"pinned": False, "starred": True}, "state": {"runState": "RUN_STATE_IDLE"}},
    }
    for cid, meta in convs.items():
        mock_srv.conversations[cid] = {"id": cid, **meta}
        _seed_jsonl(brain_dir, cid, f"Session {cid}")

    handoff_file = tmp_path / "HANDOFF.md"
    handoff_file.write_text("# Session Handoff\n", encoding="utf-8")

    result = run_lifecycle(
        LifecycleOptions(
            conv_ids=list(convs.keys()),
            export_dir=tmp_path / "exports",
            prepared_handoff=handoff_file,
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-2",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        )
    )
    assert result.ok is True
    deleted_ids = [c["conversationId"] for c in mock_srv.calls_for("DeleteConversation")]
    assert deleted_ids == ["c-idle"]
    assert set(result.skipped_running) == {"c-running", "c-cancelling"}
    assert set(result.skipped_protected) == {"c-pinned", "c-starred"}


def test_lock4_spawn_failure_blocks_delete_and_dry_run_makes_zero_writes(
    mock_srv: MockConversationServer, tmp_path: Path
) -> None:
    brain_dir = tmp_path / "brain"
    cid = "c-ok-idle"
    mock_srv.conversations[cid] = {
        "id": cid,
        "annotations": {"pinned": False, "starred": False},
        "state": {"runState": "RUN_STATE_IDLE"},
    }
    _seed_jsonl(brain_dir, cid)
    handoff_file = tmp_path / "HANDOFF.md"
    handoff_file.write_text("# Session Handoff\nBody", encoding="utf-8")

    # 1) CreateConversation HTTP 500 -> 0 DeleteConversation calls
    mock_srv.fail_create = True
    res_fail = run_lifecycle(
        LifecycleOptions(
            conv_ids=[cid],
            export_dir=tmp_path / "exports_1",
            prepared_handoff=handoff_file,
            spawn_next=True,
            project_id="proj-abc",
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-3",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        )
    )
    assert res_fail.ok is False
    assert mock_srv.calls_for("DeleteConversation") == []

    # 2) --dry-run -> 0 Create/Update/Delete calls
    mock_srv.fail_create = False
    mock_srv.calls.clear()
    res_dry = run_lifecycle(
        LifecycleOptions(
            conv_ids=[cid],
            export_dir=tmp_path / "exports_2",
            prepared_handoff=handoff_file,
            spawn_next=True,
            project_id="proj-abc",
            cleanup="delete",
            dry_run=True,
            ls_address=mock_srv.address,
            csrf_token="tok-3",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        )
    )
    assert res_dry.ok is True
    assert mock_srv.calls_for("CreateConversation") == []
    assert mock_srv.calls_for("UpdateConversation") == []
    assert mock_srv.calls_for("DeleteConversation") == []


def test_lock2b_retire_self_defers_deletion_to_reap_self_until_idle(
    mock_srv: MockConversationServer, tmp_path: Path
) -> None:
    brain_dir = tmp_path / "brain"
    self_id = "self-running-conv"
    mock_srv.conversations[self_id] = {
        "id": self_id,
        "annotations": {"pinned": False, "starred": False},
        "state": {"runState": "RUN_STATE_RUNNING"},
    }
    _seed_jsonl(brain_dir, self_id, "Active self conversation")
    handoff_file = tmp_path / "HANDOFF.md"
    handoff_file.write_text("# Session Handoff\nCarry forward", encoding="utf-8")

    # 1) --retire-self --cleanup delete WITHOUT --spawn-next must fail closed
    res_no_spawn = run_lifecycle(
        LifecycleOptions(
            conv_ids=[self_id],
            retire_self=True,
            self_conv_id=self_id,
            export_dir=tmp_path / "exports_no_spawn",
            prepared_handoff=handoff_file,
            spawn_next=False,
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-4",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        )
    )
    assert res_no_spawn.ok is False
    assert mock_srv.calls_for("DeleteConversation") == []

    # 2) With --spawn-next, CreateConversation runs with projectId & prompt,
    #    synchronous DeleteConversation is NOT called, and reap-self is scheduled.
    reaper_invocations: list[tuple[str, str]] = []

    def fake_spawn_reaper(conv_id: str, cleanup: str, **_kwargs: Any) -> None:
        reaper_invocations.append((conv_id, cleanup))

    res_ok = run_lifecycle(
        LifecycleOptions(
            conv_ids=[self_id],
            retire_self=True,
            self_conv_id=self_id,
            export_dir=tmp_path / "exports_ok",
            prepared_handoff=handoff_file,
            spawn_next=True,
            next_title="Fresh Successor",
            project_id="proj-999",
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-4",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        ),
        spawn_reaper_fn=fake_spawn_reaper,
    )
    assert res_ok.ok is True
    assert res_ok.new_conversation_id == "new-conv-1"
    create_reqs = mock_srv.calls_for("CreateConversation")
    assert len(create_reqs) == 1
    assert create_reqs[0]["projectId"] == "proj-999"
    assert create_reqs[0]["prompt"] == [{"text": "# Session Handoff\nCarry forward"}]
    # MUST NOT synchronously delete self while RUNNING
    assert mock_srv.calls_for("DeleteConversation") == []
    assert reaper_invocations == [(self_id, "delete")]

    # 3) Now test run_reap_self: flip state to RUN_STATE_IDLE on a background thread
    def flip_to_idle() -> None:
        time.sleep(0.15)
        mock_srv.conversations[self_id]["state"]["runState"] = "RUN_STATE_IDLE"

    t = threading.Thread(target=flip_to_idle, daemon=True)
    t.start()
    reaped = run_reap_self(
        conv_id=self_id,
        ls_address=mock_srv.address,
        csrf_token="tok-4",
        cleanup="delete",
        poll_interval=0.05,
        timeout=5.0,
    )
    t.join(timeout=2.0)
    assert reaped is True
    assert [c["conversationId"] for c in mock_srv.calls_for("DeleteConversation")] == [self_id]


def test_retire_self_fails_closed_when_self_conv_id_missing(
    mock_srv: MockConversationServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    brain_dir = tmp_path / "brain"
    cid = "other-idle-conv"
    mock_srv.conversations[cid] = {
        "id": cid,
        "annotations": {"pinned": False, "starred": False},
        "state": {"runState": "RUN_STATE_IDLE"},
    }
    _seed_jsonl(brain_dir, cid)
    handoff_file = tmp_path / "HANDOFF.md"
    handoff_file.write_text("# Session Handoff\nBody", encoding="utf-8")

    res = run_lifecycle(
        LifecycleOptions(
            conv_ids=[cid],
            retire_self=True,
            export_dir=tmp_path / "exports",
            prepared_handoff=handoff_file,
            spawn_next=True,
            cleanup="delete",
            ls_address=mock_srv.address,
            csrf_token="tok-5",
            conversations_dir=tmp_path / "convs",
            brain_dir=brain_dir,
        )
    )
    assert res.ok is False
    assert mock_srv.calls_for("DeleteConversation") == []
    assert mock_srv.calls_for("CreateConversation") == []
