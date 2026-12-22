"""Unified CLI entry point for session-handoff (and agy-handoff alias)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from session_handoff.distill.pipeline import DistillConfig, distill_files
from session_handoff.lifecycle import LifecycleOptions, run_lifecycle, run_reap_self
from session_handoff.mcp_server import serve_stdio
from session_handoff.settings import find_agy_cli, load_settings, resolve_api_key


def _add_lifecycle_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--conv-ids", default="", help="Comma-separated conversation IDs (oldest first)")
    sub.add_argument("--retire-self", action="store_true", help="Retire active conversation safely via reap-self")
    sub.add_argument("--export-dir", default=None, help="Backup export directory")
    sub.add_argument("--output", default=None, help="Output HANDOFF.md path when distilling inline")
    sub.add_argument("--prepared-handoff", default=None, help="Path to an existing prepared HANDOFF.md")
    sub.add_argument("--spawn-next", action="store_true", help="Create a successor conversation with HANDOFF.md")
    sub.add_argument(
        "--transfer-pin",
        action="store_true",
        help="Explicitly pin successor (requires --spawn-next) and unpin non-starred pinned old sessions before cleanup",
    )
    sub.add_argument("--next-title", default=None, help="Title for the successor conversation")
    sub.add_argument("--next-model", default=None, help="Model for the successor conversation")
    sub.add_argument(
        "--cleanup",
        choices=("delete", "archive", "none"),
        default="none",
        help="Post-handoff cleanup action (default: none)",
    )
    sub.add_argument("--dry-run", action="store_true", help="Preflight only; 0 write/delete RPCs")
    sub.add_argument("--ls-address", default=None, help="Override ANTIGRAVITY_LS_ADDRESS")
    sub.add_argument("--csrf-token", default=None, help="Override ANTIGRAVITY_CSRF_TOKEN")
    sub.add_argument("--project-id", default=None, help="Override ANTIGRAVITY_PROJECT_ID")
    sub.add_argument("--conversations-dir", default=None, help="Override conversations .db directory")
    sub.add_argument("--brain-dir", default=None, help="Override brain transcripts directory")
    sub.add_argument("--max-bytes", type=int, default=15_360, help="UTF-8 byte ceiling for HANDOFF.md")
    sub.add_argument(
        "--provider",
        choices=("auto", "antigravity", "external"),
        default="auto",
        help="Distillation provider (default: auto from settings.json)",
    )
    sub.add_argument("--agy-model", default=None, help="Override agy CLI model ID when provider=antigravity")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="session-handoff",
        description="Session Handoff (Route B): distill transcripts, manage backups, and rotate conversations safely.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 1. mcp
    subparsers.add_parser("mcp", help="Run the stdio MCP server")

    # 2. distill
    p_distill = subparsers.add_parser("distill", help="Distill ordered Markdown files into HANDOFF.md")
    p_distill.add_argument("--inputs", nargs="+", required=True, help="Ordered input Markdown files (oldest -> newest)")
    p_distill.add_argument("--output", required=True, help="Output HANDOFF.md path")
    p_distill.add_argument("--max-bytes", type=int, default=15_360, help="Maximum UTF-8 bytes (default 15360)")
    p_distill.add_argument("--stats-json", default=None, help="Optional output path for stats.json")
    p_distill.add_argument("--base-url", default=None, help="Override API base URL")
    p_distill.add_argument("--map-model", default=None, help="Override Stage 2 Map model")
    p_distill.add_argument("--reduce-model", default=None, help="Override Stage 3 Reduce model")
    p_distill.add_argument(
        "--provider",
        choices=("auto", "antigravity", "external"),
        default="auto",
        help="Distillation provider (default: auto from settings.json)",
    )
    p_distill.add_argument("--agy-model", default=None, help="Override agy CLI model ID when provider=antigravity")

    # 3. run & lifecycle alias
    p_run = subparsers.add_parser("run", help="Back up, distill/reuse, spawn successor, and safely clean up")
    _add_lifecycle_args(p_run)

    p_lifecycle = subparsers.add_parser("lifecycle", help="Alias for `run`")
    _add_lifecycle_args(p_lifecycle)

    # 4. reap-self (detached background self-reaper)
    p_reap = subparsers.add_parser("reap-self", help="Wait for RUN_STATE_IDLE then safely retire self")
    p_reap.add_argument("--conv-id", required=True)
    p_reap.add_argument("--ls-address", required=True)
    p_reap.add_argument("--csrf-token", default="")
    p_reap.add_argument("--cleanup", choices=("delete", "archive", "none"), default="delete")
    p_reap.add_argument("--poll-interval", type=float, default=1.5)
    p_reap.add_argument("--timeout", type=float, default=300.0)

    return parser


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "mcp":
        return serve_stdio()

    if args.command == "distill":
        settings = load_settings()
        fallback_reason: str | None = None
        if args.provider in ("antigravity", "external"):
            effective_provider = args.provider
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
                sys.stderr.write(
                    "Error: No API key found in HANDOFF_API_KEY, DEEPSEEK_API_KEY, OPENAI_API_KEY, or credentials.json.\n"
                )
                return 2
            api_key = resolved_key

        cfg = DistillConfig(
            api_key=api_key,
            provider=effective_provider,
            agy_model=args.agy_model if args.agy_model is not None else settings.agy_model,
            agy_effort=settings.agy_effort,
            base_url=args.base_url or settings.base_url,
            map_model=args.map_model or settings.map_model,
            reduce_model=args.reduce_model or settings.reduce_model,
            max_bytes=args.max_bytes,
            fallback_reason=fallback_reason,
        )
        input_paths = [Path(p) for p in args.inputs]
        for p in input_paths:
            if not p.exists():
                sys.stderr.write(f"Error: Input file not found: {p}\n")
                return 2

        _, stats = asyncio.run(
            distill_files(
                input_paths,
                output_path=Path(args.output),
                config=cfg,
                stats_path=Path(args.stats_json) if args.stats_json else None,
            )
        )
        sys.stdout.write(stats.model_dump_json(indent=2) + "\n")
        return 0

    if args.command in ("run", "lifecycle"):
        conv_ids = [c.strip() for c in str(args.conv_ids).split(",") if c.strip()]
        opts = LifecycleOptions(
            conv_ids=conv_ids,
            retire_self=bool(args.retire_self),
            export_dir=Path(args.export_dir) if args.export_dir else None,
            output_path=Path(args.output) if args.output else None,
            prepared_handoff=Path(args.prepared_handoff) if args.prepared_handoff else None,
            spawn_next=bool(args.spawn_next),
            transfer_pin=bool(args.transfer_pin),
            next_title=args.next_title,
            next_model=args.next_model,
            cleanup=args.cleanup,
            dry_run=bool(args.dry_run),
            ls_address=args.ls_address,
            csrf_token=args.csrf_token,
            project_id=args.project_id,
            conversations_dir=Path(args.conversations_dir) if args.conversations_dir else None,
            brain_dir=Path(args.brain_dir) if args.brain_dir else None,
            max_bytes=args.max_bytes,
            provider=args.provider,
            agy_model=args.agy_model,
        )
        result = run_lifecycle(opts)
        sys.stdout.write(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return 0 if result.ok else 2

    if args.command == "reap-self":
        ok = run_reap_self(
            conv_id=args.conv_id,
            ls_address=args.ls_address,
            csrf_token=args.csrf_token,
            cleanup=args.cleanup,
            poll_interval=args.poll_interval,
            timeout=args.timeout,
        )
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
