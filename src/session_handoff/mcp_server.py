"""Pure-stdout JSON-RPC 2.0 MCP stdio server for session-handoff."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from session_handoff import __version__
from session_handoff.distill.pipeline import DistillConfig, distill_files
from session_handoff.distill.stage2_map import MapRunner
from session_handoff.distill.stage3_reduce import ReduceRunner
from session_handoff.distill.stage4_provenance import SupplementRunner
from session_handoff.exporter import ExportError, export_conversation, verify_backup
from session_handoff.settings import (
    get_plugin_data_dir,
    get_status,
    load_settings,
    resolve_api_key,
    save_settings,
)

# Strictly route all logging to stderr so stdout carries ONLY JSON-RPC frames
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "handoff_prepare",
        "description": (
            "Export and verify non-empty Markdown backups for the ordered conversation_ids "
            "(oldest first, latest last), distill them via Route B into a <= max_bytes HANDOFF.md "
            "(saved under PLUGIN_DATA/handoffs/ and export_dir), and return backup receipts, paths, "
            "telemetry stats, and handoff summary."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "Ordered list of conversation IDs (oldest first, latest last).",
                },
                "export_dir": {
                    "type": "string",
                    "description": "Optional override directory for transcript backups and HANDOFF.md.",
                },
                "max_bytes": {
                    "type": "integer",
                    "default": 15360,
                    "minimum": 1024,
                    "description": "Maximum UTF-8 byte budget for HANDOFF.md (default 15360).",
                },
            },
            "required": ["conversation_ids"],
        },
    },
    {
        "name": "handoff_configure",
        "description": (
            "Persist non-secret Session Handoff preferences (base_url, map_model, reduce_model, "
            "export_dir) to PLUGIN_DATA/settings.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_url": {"type": "string", "description": "OpenAI-compatible API base URL."},
                "map_model": {"type": "string", "description": "Model for Stage 2 concurrent Map."},
                "reduce_model": {
                    "type": "string",
                    "description": "Reasoning model for Stage 3 global conflict arbitration Reduce.",
                },
                "export_dir": {"type": "string", "description": "Default transcript backup directory."},
            },
        },
    },
    {
        "name": "handoff_status",
        "description": (
            "Return current effective non-secret configuration and whether HANDOFF_API_KEY "
            "(or fallback API key) is ready. Never echoes API key plaintext."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


async def handle_tool_call(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    conversations_dir: Path | None = None,
    brain_dir: Path | None = None,
    map_runner: MapRunner | None = None,
    reduce_runner: ReduceRunner | None = None,
    supplement_runner: SupplementRunner | None = None,
) -> dict[str, Any]:
    """Dispatch one MCP tool call and return a JSON-serializable result dict."""
    args = arguments or {}

    if name == "handoff_status":
        return {"ok": True, **get_status()}

    if name == "handoff_configure":
        updated = save_settings(
            base_url=args.get("base_url"),
            map_model=args.get("map_model"),
            reduce_model=args.get("reduce_model"),
            export_dir=args.get("export_dir"),
        )
        status = get_status()
        status["configured_settings"] = updated.model_dump()
        return {"ok": True, **status}

    if name == "handoff_prepare":
        conv_ids = args.get("conversation_ids")
        if not isinstance(conv_ids, list) or not [c for c in conv_ids if str(c).strip()]:
            return {"ok": False, "error": "conversation_ids must be a non-empty list of strings."}

        api_key, _ = resolve_api_key()
        if not api_key:
            return {
                "ok": False,
                "error": (
                    "HANDOFF_API_KEY is not configured. Open the Session Handoff plugin page "
                    "in Customizations to enter your API key."
                ),
            }

        settings = load_settings()
        export_dir_arg = args.get("export_dir")
        export_dir = (
            Path(str(export_dir_arg)).expanduser()
            if export_dir_arg and str(export_dir_arg).strip()
            else settings.resolved_export_dir()
        )
        max_bytes = int(args.get("max_bytes") or 15_360)

        # Fail-closed backup & verification
        receipts = []
        for raw_cid in conv_ids:
            cid = str(raw_cid).strip()
            if not cid:
                continue
            try:
                rec = export_conversation(
                    cid,
                    export_dir=export_dir,
                    conversations_dir=conversations_dir,
                    brain_dir=brain_dir,
                )
                check = verify_backup(rec.filepath)
                if not check.valid:
                    return {
                        "ok": False,
                        "error": f"Backup verification failed for '{cid}': {check.reason}",
                    }
                receipts.append(rec)
            except ExportError as exc:
                return {"ok": False, "error": str(exc)}

        ts_slug = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        handoffs_dir = get_plugin_data_dir() / "handoffs"
        handoffs_dir.mkdir(parents=True, exist_ok=True)
        handoff_path = handoffs_dir / f"{ts_slug}_HANDOFF.md"
        export_handoff_path = export_dir / f"{ts_slug}_HANDOFF.md"

        cfg = DistillConfig(
            api_key=api_key,
            base_url=settings.base_url,
            map_model=settings.map_model,
            reduce_model=settings.reduce_model,
            max_bytes=max_bytes,
        )
        handoff_md, stats = await distill_files(
            [r.filepath for r in receipts],
            output_path=handoff_path,
            config=cfg,
            map_runner=map_runner,
            reduce_runner=reduce_runner,
            supplement_runner=supplement_runner,
        )
        export_dir.mkdir(parents=True, exist_ok=True)
        export_handoff_path.write_text(handoff_md, encoding="utf-8")

        summary_preview = "\n".join(handoff_md.splitlines()[:20])
        return {
            "ok": True,
            "handoff_path": str(handoff_path),
            "export_handoff_path": str(export_handoff_path),
            "backups": [
                {
                    "conv_id": r.conv_id,
                    "filepath": str(r.filepath),
                    "message_count": r.message_count,
                    "size_bytes": r.size_bytes,
                    "source": r.source,
                }
                for r in receipts
            ],
            "stats": stats.model_dump(),
            "summary_preview": summary_preview,
        }

    return {"ok": False, "error": f"Unknown tool: {name}"}


def _write_jsonrpc(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def _process_request(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    # Notifications have no id and expect no response
    if req_id is None:
        return None

    if method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "session-handoff",
                    "version": __version__,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments")
        try:
            payload = await handle_tool_call(
                tool_name,
                tool_args if isinstance(tool_args, dict) else {},
            )
            is_error = not bool(payload.get("ok", True))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": is_error,
                },
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
                        }
                    ],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def serve_stdio() -> int:
    """Run the JSON-RPC 2.0 MCP server on stdin/stdout until EOF."""
    _ensure_utf8_stdio()
    loop = asyncio.new_event_loop()
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError as exc:
                _write_jsonrpc(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                )
                continue
            if not isinstance(req, dict):
                continue
            resp = loop.run_until_complete(_process_request(req))
            if resp is not None:
                _write_jsonrpc(resp)
    finally:
        loop.close()
    return 0
