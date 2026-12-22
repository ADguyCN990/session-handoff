"""Conversation lifecycle orchestration enforcing 4 non-negotiable safety locks."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from session_handoff.conversations_client import ConversationClient, ConversationServiceError
from session_handoff.distill.pipeline import DistillConfig, default_stats_path, distill_files
from session_handoff.exporter import ExportError, ExportReceipt, export_conversation, verify_backup
from session_handoff.proc_utils import windows_no_window_kwargs
from session_handoff.settings import find_agy_cli, load_settings, resolve_api_key

CleanupMode = Literal["delete", "archive", "none"]


@dataclass
class LifecycleOptions:
    conv_ids: list[str] = field(default_factory=list)
    retire_self: bool = False
    self_conv_id: str | None = None
    export_dir: Path | None = None
    output_path: Path | None = None
    prepared_handoff: Path | None = None
    spawn_next: bool = False
    transfer_pin: bool = False
    next_title: str | None = None
    next_model: str | None = None
    cleanup: CleanupMode = "none"
    dry_run: bool = False
    ls_address: str | None = None
    csrf_token: str | None = None
    project_id: str | None = None
    conversations_dir: Path | None = None
    brain_dir: Path | None = None
    max_bytes: int = 15_360
    provider: str = "auto"
    agy_model: str | None = None


@dataclass
class LifecycleResult:
    ok: bool
    error: str = ""
    handoff_path: Path | None = None
    backup_receipts: list[ExportReceipt] = field(default_factory=list)
    new_conversation_id: str | None = None
    pin_transferred_to: str | None = None
    unpinned: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    archived: list[str] = field(default_factory=list)
    deferred_self_reap: list[str] = field(default_factory=list)
    skipped_running: list[str] = field(default_factory=list)
    skipped_protected: list[str] = field(default_factory=list)
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error": self.error,
            "handoff_path": str(self.handoff_path) if self.handoff_path else None,
            "backups": [
                {
                    "conv_id": r.conv_id,
                    "filepath": str(r.filepath),
                    "message_count": r.message_count,
                    "size_bytes": r.size_bytes,
                    "source": r.source,
                }
                for r in self.backup_receipts
            ],
            "new_conversation_id": self.new_conversation_id,
            "pin_transferred_to": self.pin_transferred_to,
            "unpinned": self.unpinned,
            "deleted": self.deleted,
            "archived": self.archived,
            "deferred_self_reap": self.deferred_self_reap,
            "skipped_running": self.skipped_running,
            "skipped_protected": self.skipped_protected,
            "dry_run": self.dry_run,
        }


def _is_pinned(conv_obj: dict[str, Any]) -> bool:
    ann = conv_obj.get("annotations")
    if not isinstance(ann, dict):
        return False
    return bool(ann.get("pinned"))


def _is_starred(conv_obj: dict[str, Any]) -> bool:
    ann = conv_obj.get("annotations")
    if not isinstance(ann, dict):
        return False
    return bool(ann.get("starred"))


def _is_protected(conv_obj: dict[str, Any]) -> bool:
    return _is_pinned(conv_obj) or _is_starred(conv_obj)


def _run_state(conv_obj: dict[str, Any]) -> str:
    state = conv_obj.get("state")
    if not isinstance(state, dict):
        return ""
    return str(state.get("runState") or "")


def spawn_detached_reaper(
    conv_id: str,
    cleanup: str,
    *,
    ls_address: str,
    csrf_token: str,
    poll_interval: float = 1.5,
    timeout: float = 300.0,
) -> None:
    """Spawn an OS-detached background process to reap self only after RUN_STATE_IDLE."""
    cmd = [
        sys.executable,
        "-m",
        "session_handoff.cli",
        "reap-self",
        "--conv-id",
        conv_id,
        "--ls-address",
        ls_address,
        "--csrf-token",
        csrf_token,
        "--cleanup",
        cleanup,
        "--poll-interval",
        str(poll_interval),
        "--timeout",
        str(timeout),
    ]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        **windows_no_window_kwargs(detached=True),
    }
    subprocess.Popen(cmd, **kwargs)


def run_reap_self(
    *,
    conv_id: str,
    ls_address: str,
    csrf_token: str = "",
    cleanup: CleanupMode = "delete",
    poll_interval: float = 1.5,
    timeout: float = 300.0,
) -> bool:
    """Poll GetConversation until RUN_STATE_IDLE, re-verify Lock ③ (pinned/starred), then cleanup."""
    if cleanup == "none":
        return True

    client = ConversationClient(ls_address=ls_address, csrf_token=csrf_token)
    deadline = time.monotonic() + timeout

    while time.monotonic() <= deadline:
        try:
            conv = client.get_conversation(conv_id)
        except ConversationServiceError:
            return False

        # Lock ③: Absolute protection for pinned/starred
        if _is_protected(conv):
            return False

        if _run_state(conv) == "RUN_STATE_IDLE":
            try:
                if cleanup == "delete":
                    client.delete_conversation(conv_id)
                elif cleanup == "archive":
                    client.update_conversation(conv_id, annotations={"archived": True})
            except ConversationServiceError:
                return False
            return True

        time.sleep(max(0.02, poll_interval))

    return False


def run_lifecycle(
    options: LifecycleOptions,
    *,
    spawn_reaper_fn: Callable[..., None] | None = None,
) -> LifecycleResult:
    """Execute backup -> (distill or reuse) -> spawn-next -> 4-lock safe cleanup."""
    settings = load_settings()
    export_dir = options.export_dir or settings.resolved_export_dir()
    self_id = (
        options.self_conv_id
        if options.self_conv_id is not None
        else os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    )
    ls_address = (
        options.ls_address
        if options.ls_address is not None
        else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    )
    csrf_token = (
        options.csrf_token
        if options.csrf_token is not None
        else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    )
    project_id = (
        options.project_id
        if options.project_id is not None
        else os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    )

    # Lock ②b fail-closed: --retire-self requires a resolvable self conversation ID
    if options.retire_self and not self_id:
        return LifecycleResult(
            ok=False,
            error="Safety Lock ②: --retire-self requires ANTIGRAVITY_CONVERSATION_ID (or self_conv_id).",
            dry_run=options.dry_run,
        )

    # Build ordered deduplicated target list
    target_ids: list[str] = []
    for cid in options.conv_ids:
        c = cid.strip()
        if c and c not in target_ids:
            target_ids.append(c)
    if options.retire_self and self_id and self_id not in target_ids:
        target_ids.append(self_id)

    if not target_ids:
        return LifecycleResult(
            ok=False,
            error="No target conversation IDs provided (pass --conv-ids or --retire-self with ANTIGRAVITY_CONVERSATION_ID).",
            dry_run=options.dry_run,
        )

    # Lock ③ pre-check: --transfer-pin MUST pair with --spawn-next
    if options.transfer_pin and not options.spawn_next:
        return LifecycleResult(
            ok=False,
            error="Safety Lock ③: --transfer-pin requires --spawn-next.",
            dry_run=options.dry_run,
        )

    # Lock ④ pre-check: --retire-self with --cleanup delete MUST pair with --spawn-next
    if options.retire_self and options.cleanup == "delete" and not options.spawn_next:
        return LifecycleResult(
            ok=False,
            error="Safety Lock ④: --retire-self with --cleanup delete requires --spawn-next.",
            dry_run=options.dry_run,
        )

    # Lock ①: Fail-Closed backup and non-empty verification for EVERY target conversation
    receipts: list[ExportReceipt] = []
    for cid in target_ids:
        try:
            receipt = export_conversation(
                cid,
                export_dir=export_dir,
                conversations_dir=options.conversations_dir,
                brain_dir=options.brain_dir,
            )
            check = verify_backup(receipt.filepath)
            if not check.valid:
                return LifecycleResult(
                    ok=False,
                    error=f"Safety Lock ①: Backup verification failed for '{cid}' ({check.reason}).",
                    backup_receipts=receipts,
                    dry_run=options.dry_run,
                )
            receipts.append(receipt)
        except ExportError as exc:
            return LifecycleResult(
                ok=False,
                error=f"Safety Lock ①: Fail-closed backup failed for '{cid}': {exc}",
                backup_receipts=receipts,
                dry_run=options.dry_run,
            )

    # Obtain HANDOFF.md (reuse --prepared-handoff or run Route B distillation)
    handoff_path: Path | None = None
    handoff_text = ""
    if options.prepared_handoff is not None:
        if not options.prepared_handoff.exists() or options.prepared_handoff.stat().st_size <= 0:
            return LifecycleResult(
                ok=False,
                error=f"Prepared handoff file is missing or empty: {options.prepared_handoff}",
                backup_receipts=receipts,
                dry_run=options.dry_run,
            )
        handoff_path = options.prepared_handoff
        handoff_text = handoff_path.read_text(encoding="utf-8")
        if not handoff_text.strip():
            return LifecycleResult(
                ok=False,
                error=f"Prepared handoff file contains only whitespace: {options.prepared_handoff}",
                backup_receipts=receipts,
                dry_run=options.dry_run,
            )
    elif options.output_path is not None or options.spawn_next:
        fallback_reason: str | None = None
        if options.provider in ("antigravity", "external"):
            effective_provider = options.provider
        else:
            effective_provider = settings.provider
            if effective_provider == "antigravity" and not find_agy_cli():
                resolved_key, _ = resolve_api_key()
                if resolved_key:
                    effective_provider = "external"
                    fallback_reason = "agy_cli_not_found"
        api_key = ""
        if effective_provider == "external":
            resolved_key, _ = resolve_api_key()
            if not resolved_key:
                return LifecycleResult(
                    ok=False,
                    error="No API key found in HANDOFF_API_KEY / DEEPSEEK_API_KEY / OPENAI_API_KEY / credentials.json.",
                    backup_receipts=receipts,
                    dry_run=options.dry_run,
                )
            api_key = resolved_key
        out_path = options.output_path or (export_dir / "HANDOFF.md")
        cfg = DistillConfig(
            api_key=api_key,
            provider=effective_provider,
            agy_model=options.agy_model if options.agy_model is not None else settings.agy_model,
            agy_effort=settings.agy_effort,
            base_url=settings.base_url,
            map_model=settings.map_model,
            reduce_model=settings.reduce_model,
            max_bytes=options.max_bytes,
            fallback_reason=fallback_reason,
        )
        try:
            handoff_text, _stats = asyncio.run(
                distill_files(
                    [r.filepath for r in receipts],
                    output_path=out_path,
                    config=cfg,
                    stats_path=default_stats_path(out_path),
                )
            )
        except Exception as exc:  # noqa: BLE001
            return LifecycleResult(
                ok=False,
                error=f"Distillation failed: {exc}",
                backup_receipts=receipts,
                dry_run=options.dry_run,
            )
        handoff_path = out_path

    needs_rpc = options.spawn_next or options.cleanup != "none"
    if not needs_rpc:
        return LifecycleResult(
            ok=True,
            handoff_path=handoff_path,
            backup_receipts=receipts,
            dry_run=options.dry_run,
        )

    if not ls_address:
        return LifecycleResult(
            ok=False,
            error="ANTIGRAVITY_LS_ADDRESS (--ls-address) is required for spawn/cleanup operations.",
            handoff_path=handoff_path,
            backup_receipts=receipts,
            dry_run=options.dry_run,
        )

    client = ConversationClient(ls_address=ls_address, csrf_token=csrf_token)

    # Preflight read-only inspection via GetConversation for cleanup targets
    conv_states: dict[str, dict[str, Any]] = {}
    if options.cleanup != "none":
        for cid in target_ids:
            try:
                conv_states[cid] = client.get_conversation(cid)
            except ConversationServiceError as exc:
                return LifecycleResult(
                    ok=False,
                    error=f"Failed to inspect conversation '{cid}' before cleanup: {exc}",
                    handoff_path=handoff_path,
                    backup_receipts=receipts,
                    dry_run=options.dry_run,
                )

    # Lock ④: --dry-run makes 0 Create / Update / Delete calls
    can_transfer_pin = bool(options.transfer_pin and options.spawn_next)
    if options.dry_run:
        res = LifecycleResult(
            ok=True,
            handoff_path=handoff_path,
            backup_receipts=receipts,
            dry_run=True,
        )
        for cid, conv in conv_states.items():
            if _is_starred(conv) or (_is_pinned(conv) and not can_transfer_pin):
                res.skipped_protected.append(cid)
            elif bool(self_id) and cid == self_id and not options.retire_self:
                res.skipped_running.append(cid)
            elif cid != self_id and _run_state(conv) != "RUN_STATE_IDLE":
                res.skipped_running.append(cid)
        return res

    # Lock ④: Spawn successor BEFORE any deletion/archiving
    new_conv_id: str | None = None
    pin_transferred_to: str | None = None
    if options.spawn_next:
        try:
            created = client.create_conversation(
                prompt_text=handoff_text,
                project_id=project_id or None,
                title=options.next_title,
                model=options.next_model,
            )
            new_conv_id = str(created.get("id") or "").strip() or None
            if not new_conv_id:
                raise ConversationServiceError("CreateConversation", 200, "Empty conversation id")
        except ConversationServiceError as exc:
            return LifecycleResult(
                ok=False,
                error=f"Safety Lock ④: CreateConversation failed; aborting with 0 deletions: {exc}",
                handoff_path=handoff_path,
                backup_receipts=receipts,
                dry_run=False,
            )

        if can_transfer_pin:
            pin_annotations: dict[str, Any] = {"pinned": True}
            created_ann = created.get("annotations") if isinstance(created.get("annotations"), dict) else {}
            preserved_title = options.next_title or str(created_ann.get("title") or "").strip()
            if preserved_title:
                pin_annotations["title"] = preserved_title
            try:
                client.update_conversation(new_conv_id, annotations=pin_annotations)
                pin_transferred_to = new_conv_id
            except ConversationServiceError as exc:
                return LifecycleResult(
                    ok=False,
                    error=(
                        f"Safety Lock ③: Failed to pin successor '{new_conv_id}' during --transfer-pin; "
                        f"aborting fail-closed with 0 unpins and 0 deletions: {exc}"
                    ),
                    handoff_path=handoff_path,
                    backup_receipts=receipts,
                    new_conversation_id=new_conv_id,
                    dry_run=False,
                )

    res = LifecycleResult(
        ok=True,
        handoff_path=handoff_path,
        backup_receipts=receipts,
        new_conversation_id=new_conv_id,
        pin_transferred_to=pin_transferred_to,
        dry_run=False,
    )

    if options.cleanup == "none":
        return res

    reaper = spawn_reaper_fn or spawn_detached_reaper

    for cid in target_ids:
        conv = conv_states[cid]

        # Lock ③: Starred conversations are NEVER unpinned, deleted, or archived.
        # Pinned (non-starred) conversations are protected unless --transfer-pin + --spawn-next succeeded.
        if _is_starred(conv):
            res.skipped_protected.append(cid)
            continue

        was_pinned = _is_pinned(conv)
        if was_pinned and not can_transfer_pin:
            res.skipped_protected.append(cid)
            continue

        state = _run_state(conv)
        is_self = bool(self_id) and cid == self_id

        if is_self:
            if not options.retire_self:
                res.skipped_running.append(cid)
                continue
            if was_pinned:
                try:
                    client.update_conversation(cid, annotations={"pinned": False})
                    res.unpinned.append(cid)
                except ConversationServiceError:
                    res.skipped_protected.append(cid)
                    continue
            # Lock ②b: NEVER synchronously delete self while RUNNING; detach reap-self
            reaper(
                cid,
                options.cleanup,
                ls_address=ls_address,
                csrf_token=csrf_token,
            )
            res.deferred_self_reap.append(cid)
            continue

        # Lock ②a: Non-self conversations MUST be RUN_STATE_IDLE
        if state != "RUN_STATE_IDLE":
            res.skipped_running.append(cid)
            continue

        if was_pinned:
            try:
                client.update_conversation(cid, annotations={"pinned": False})
                res.unpinned.append(cid)
            except ConversationServiceError:
                res.skipped_protected.append(cid)
                continue

        if options.cleanup == "delete":
            client.delete_conversation(cid)
            res.deleted.append(cid)
        elif options.cleanup == "archive":
            client.update_conversation(cid, annotations={"archived": True})
            res.archived.append(cid)

    return res
