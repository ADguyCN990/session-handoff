"""Pure-stdout JSON-RPC 2.0 MCP stdio server with official MCP App (ui://) support."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from session_handoff import __version__
from session_handoff.distill.agy_provider import AgyRunner
from session_handoff.distill.pipeline import DistillConfig, default_stats_path, distill_files
from session_handoff.distill.stage2_map import MapRunner
from session_handoff.distill.stage3_reduce import ReduceRunner
from session_handoff.distill.stage4_provenance import SupplementRunner
from session_handoff.exporter import ExportError, export_conversation, verify_backup
from session_handoff.proc_utils import windows_no_window_kwargs
from session_handoff.settings import (
    clear_credentials,
    get_plugin_data_dir,
    get_status,
    load_settings,
    resolve_api_key,
    save_credentials,
    save_settings,
)

# Strictly route all logging to stderr so stdout carries ONLY JSON-RPC frames
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

UI_SETTINGS_URI = "ui://session-handoff/settings.html"
UI_MIME_TYPE = "text/html;profile=mcp-app"

MCP_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": UI_SETTINGS_URI,
        "name": "Session Handoff Settings",
        "description": (
            "Visual settings panel for switching between Antigravity native quota (agy CLI) "
            "and external OpenAI-compatible / DeepSeek APIs."
        ),
        "mimeType": UI_MIME_TYPE,
        "_meta": {"ui": {"prefersBorder": False}},
    }
]

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "handoff_prepare",
        "description": (
            "Export and verify non-empty Markdown backups for the ordered conversation_ids "
            "(oldest first, latest last), distill them into a <= max_bytes HANDOFF.md using "
            "the active provider (Antigravity native quota or external API), and return backup "
            "receipts, paths, telemetry stats, and handoff summary."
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
                "provider": {
                    "type": "string",
                    "enum": ["auto", "antigravity", "external"],
                    "description": "Optional provider override for this run (defaults to configured provider).",
                },
            },
            "required": ["conversation_ids"],
        },
    },
    {
        "name": "handoff_configure",
        "description": (
            "Persist non-secret Session Handoff preferences (provider, agy_model, agy_effort, "
            "base_url, map_model, reduce_model, export_dir) to PLUGIN_DATA/settings.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {
                    "type": "string",
                    "enum": ["antigravity", "external"],
                    "description": "Distillation engine: 'antigravity' (native agy CLI) or 'external' (OpenAI-compatible API).",
                },
                "agy_model": {"type": "string", "description": "Optional agy CLI model ID (empty = CLI default)."},
                "agy_effort": {
                    "type": "string",
                    "enum": ["default", "none", "low", "medium", "high", "xhigh", "max"],
                    "description": "Reasoning effort passed to agy CLI ('default' follows CLI default).",
                },
                "base_url": {"type": "string", "description": "OpenAI-compatible API base URL."},
                "map_model": {"type": "string", "description": "Model for Stage 2 external Map."},
                "reduce_model": {
                    "type": "string",
                    "description": "Reasoning model for Stage 3 external global conflict arbitration Reduce.",
                },
                "export_dir": {"type": "string", "description": "Default transcript backup directory."},
            },
        },
    },
    {
        "name": "handoff_status",
        "description": (
            "Return current effective non-secret configuration, agy CLI readiness, and masked "
            "API key status. Never echoes API key plaintext."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "handoff_open_settings",
        "title": "Session Handoff",
        "description": (
            "Open the visual Session Handoff MCP App settings panel to switch between "
            "Antigravity native quota and external APIs or configure private API credentials."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
        "_meta": {
            "ui": {"resourceUri": UI_SETTINGS_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Session Handoff"},
                    {"type": "global", "title": "Session Handoff"},
                ]
            },
        },
    },
    {
        "name": "handoff_app_save_config",
        "description": "App-only tool to save settings and private credentials.json vault entries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["antigravity", "external"]},
                "agy_model": {"type": "string"},
                "agy_effort": {"type": "string"},
                "base_url": {"type": "string"},
                "map_model": {"type": "string"},
                "reduce_model": {"type": "string"},
                "export_dir": {"type": "string"},
                "api_key": {"type": "string"},
                "clear_api_key": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "handoff_app_test_provider",
        "description": "App-only tool to test connectivity for Antigravity CLI or an external OpenAI-compatible API.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["antigravity", "external"]},
                "agy_model": {"type": "string"},
                "base_url": {"type": "string"},
                "api_key": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


def _load_settings_html() -> str:
    override = os.environ.get("SESSION_HANDOFF_UI_HTML", "").strip()
    html_path = Path(override) if override else (Path(__file__).resolve().parent / "ui" / "settings.html")
    return html_path.read_text(encoding="utf-8")


async def _test_provider_connectivity(args: dict[str, Any]) -> dict[str, Any]:
    settings = load_settings()
    provider = str(args.get("provider") or settings.provider).strip().lower()
    t0 = time.monotonic()

    if provider == "antigravity":
        agy_bin = shutil.which("agy")
        if not agy_bin:
            return {
                "ok": False,
                "provider": "antigravity",
                "detail": "Official `agy` CLI not found on PATH.",
                "latency_ms": round((time.monotonic() - t0) * 1000),
            }
        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **windows_no_window_kwargs(),
            )
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=8.0)
            latency_ms = round((time.monotonic() - t0) * 1000)
            ver = out_b.decode("utf-8", errors="replace").strip() or err_b.decode("utf-8", errors="replace").strip()
            if proc.returncode == 0:
                return {
                    "ok": True,
                    "provider": "antigravity",
                    "version": ver,
                    "detail": f"agy CLI ready ({ver or 'ok'})",
                    "latency_ms": latency_ms,
                }
            return {
                "ok": False,
                "provider": "antigravity",
                "detail": f"agy --version exited {proc.returncode}: {ver[:200]}",
                "latency_ms": latency_ms,
            }
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "provider": "antigravity",
                "detail": "agy --version timed out after 8s.",
                "latency_ms": round((time.monotonic() - t0) * 1000),
            }
        except OSError as exc:
            return {
                "ok": False,
                "provider": "antigravity",
                "detail": f"Failed to execute agy: {exc}",
                "latency_ms": round((time.monotonic() - t0) * 1000),
            }

    # External OpenAI-compatible provider test
    base_url = str(args.get("base_url") or settings.base_url).strip().rstrip("/")
    supplied_key = str(args.get("api_key") or "").strip()
    if supplied_key:
        api_key = supplied_key
    else:
        api_key, _ = resolve_api_key()

    if not api_key:
        return {
            "ok": False,
            "provider": "external",
            "detail": "No API key provided or stored in credentials.json / environment.",
            "latency_ms": round((time.monotonic() - t0) * 1000),
        }

    if any(ch in api_key for ch in ("\r", "\n")):
        return {
            "ok": False,
            "provider": "external",
            "detail": "Invalid API key format (contains newline characters).",
            "latency_ms": round((time.monotonic() - t0) * 1000),
        }

    url = f"{base_url}/models"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        latency_ms = round((time.monotonic() - t0) * 1000)
        if resp.status_code == 200:
            model_count = 0
            try:
                body = resp.json()
                if isinstance(body, dict) and isinstance(body.get("data"), list):
                    model_count = len(body["data"])
            except ValueError:
                pass
            return {
                "ok": True,
                "provider": "external",
                "status_code": 200,
                "model_count": model_count,
                "detail": f"Connected to {base_url} ({model_count} models available)",
                "latency_ms": latency_ms,
            }
        return {
            "ok": False,
            "provider": "external",
            "status_code": resp.status_code,
            "detail": f"HTTP {resp.status_code} from {url}",
            "latency_ms": latency_ms,
        }
    except Exception as exc:  # noqa: BLE001
        # Sanitize all exceptions (both raw and repr-escaped forms) so API key is never echoed
        safe_err = str(exc).replace(api_key, "***").replace(repr(api_key).strip("'\""), "***")
        return {
            "ok": False,
            "provider": "external",
            "detail": f"Connection error: {safe_err}",
            "latency_ms": round((time.monotonic() - t0) * 1000),
        }


async def handle_tool_call(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    conversations_dir: Path | None = None,
    brain_dir: Path | None = None,
    map_runner: MapRunner | None = None,
    reduce_runner: ReduceRunner | None = None,
    supplement_runner: SupplementRunner | None = None,
    agy_runner: AgyRunner | None = None,
) -> dict[str, Any]:
    """Dispatch one MCP tool call and return a JSON-serializable result dict."""
    args = arguments or {}

    if name == "handoff_status":
        return {"ok": True, **get_status()}

    if name == "handoff_open_settings":
        return {"ok": True, **get_status()}

    if name == "handoff_configure":
        raw_effort = args.get("agy_effort")
        if isinstance(raw_effort, str) and raw_effort.strip().lower() == "default":
            raw_effort = ""
        updated = save_settings(
            provider=args.get("provider"),
            agy_model=args.get("agy_model"),
            agy_effort=raw_effort,
            base_url=args.get("base_url"),
            map_model=args.get("map_model"),
            reduce_model=args.get("reduce_model"),
            export_dir=args.get("export_dir"),
        )
        status = get_status()
        status["configured_settings"] = updated.model_dump()
        return {"ok": True, **status}

    if name == "handoff_app_save_config":
        if args.get("clear_api_key"):
            clear_credentials()
        elif isinstance(args.get("api_key"), str) and args["api_key"].strip():
            save_credentials(args["api_key"].strip())

        save_settings(
            provider=args.get("provider"),
            agy_model=args.get("agy_model"),
            agy_effort=args.get("agy_effort"),
            base_url=args.get("base_url"),
            map_model=args.get("map_model"),
            reduce_model=args.get("reduce_model"),
            export_dir=args.get("export_dir"),
        )
        return {"ok": True, **get_status()}

    if name == "handoff_app_test_provider":
        return await _test_provider_connectivity(args)

    if name == "handoff_prepare":
        conv_ids = args.get("conversation_ids")
        if not isinstance(conv_ids, list) or not [c for c in conv_ids if str(c).strip()]:
            return {"ok": False, "error": "conversation_ids must be a non-empty list of strings."}

        settings = load_settings()
        req_provider = str(args.get("provider") or "auto").strip().lower()
        if req_provider in ("antigravity", "external"):
            effective_provider = req_provider
        elif map_runner is not None or reduce_runner is not None:
            # Backward-compatible test hook routing when external runners are injected
            effective_provider = "external"
        else:
            effective_provider = settings.provider

        api_key = ""
        if effective_provider == "external":
            resolved_key, _ = resolve_api_key()
            if not resolved_key:
                return {
                    "ok": False,
                    "error": (
                        "External provider selected, but no API key is configured. "
                        "Run /handoff config (handoff_open_settings) to save your key privately."
                    ),
                }
            api_key = resolved_key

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
        stats_path = default_stats_path(handoff_path)
        export_handoff_path = export_dir / f"{ts_slug}_HANDOFF.md"
        export_stats_path = default_stats_path(export_handoff_path)

        cfg = DistillConfig(
            api_key=api_key,
            provider=effective_provider,
            agy_model=settings.agy_model,
            agy_effort=settings.agy_effort,
            base_url=settings.base_url,
            map_model=settings.map_model,
            reduce_model=settings.reduce_model,
            max_bytes=max_bytes,
        )
        handoff_md, stats = await distill_files(
            [r.filepath for r in receipts],
            output_path=handoff_path,
            config=cfg,
            stats_path=stats_path,
            map_runner=map_runner,
            reduce_runner=reduce_runner,
            supplement_runner=supplement_runner,
            agy_runner=agy_runner,
        )
        export_dir.mkdir(parents=True, exist_ok=True)
        export_handoff_path.write_text(handoff_md, encoding="utf-8")
        export_stats_path.write_text(stats.model_dump_json(indent=2) + "\n", encoding="utf-8")

        summary_preview = "\n".join(handoff_md.splitlines()[:20])
        return {
            "ok": True,
            "provider": effective_provider,
            "handoff_path": str(handoff_path),
            "stats_path": str(stats_path),
            "export_handoff_path": str(export_handoff_path),
            "export_stats_path": str(export_stats_path),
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
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {
                    "name": "session-handoff",
                    "version": __version__,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": MCP_RESOURCES}}

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri != UI_SETTINGS_URI:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
            }
        try:
            html_text = _load_settings_html()
        except OSError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": f"Failed to load settings UI: {exc}"},
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "contents": [
                    {
                        "uri": UI_SETTINGS_URI,
                        "mimeType": UI_MIME_TYPE,
                        "text": html_text,
                    }
                ]
            },
        }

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
            result_obj: dict[str, Any] = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False, indent=2),
                    }
                ],
                "isError": is_error,
            }
            if tool_name in (
                "handoff_open_settings",
                "handoff_app_save_config",
                "handoff_app_test_provider",
            ):
                result_obj["structuredContent"] = payload
            return {"jsonrpc": "2.0", "id": req_id, "result": result_obj}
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
