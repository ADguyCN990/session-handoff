"""Tests for hooks/auto_update.py and CLI entry points (session-handoff / agy-handoff)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from session_handoff.cli import build_parser

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
AUTO_UPDATE_SCRIPT = PLUGIN_ROOT / "scripts" / "auto_update.py"


def test_auto_update_hook_returns_empty_json_and_throttles(tmp_path: Path) -> None:
    """SessionStart hook must emit valid '{}' on stdout, exit 0 quickly, and write throttle state."""
    env = os.environ.copy()
    env["PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["PLUGIN_DATA"] = str(tmp_path)
    env["SESSION_HANDOFF_SKIP_BG_SPAWN"] = "1"

    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(AUTO_UPDATE_SCRIPT)],
        input=json.dumps({"hookEventName": "SessionStart", "conversationId": "test-1"}),
        text=True,
        capture_output=True,
        env=env,
        timeout=5,
        check=False,
    )
    elapsed = time.monotonic() - t0

    assert proc.returncode == 0
    assert json.loads(proc.stdout.strip()) == {}
    assert elapsed < 3.0

    state_file = tmp_path / "update_state.json"
    assert state_file.exists()
    state_1 = json.loads(state_file.read_text(encoding="utf-8"))
    assert "last_checked_ts" in state_1

    # Second run within 24h must be throttled and keep the same timestamp
    proc2 = subprocess.run(
        [sys.executable, str(AUTO_UPDATE_SCRIPT)],
        input="{}",
        text=True,
        capture_output=True,
        env=env,
        timeout=5,
        check=False,
    )
    assert proc2.returncode == 0
    assert json.loads(proc2.stdout.strip()) == {}
    state_2 = json.loads(state_file.read_text(encoding="utf-8"))
    assert state_2["last_checked_ts"] == state_1["last_checked_ts"]


def test_cli_parser_supports_all_contract_subcommands_and_flags() -> None:
    parser = build_parser()

    ns_distill = parser.parse_args(
        [
            "distill",
            "--inputs",
            "a.md",
            "b.md",
            "--output",
            "out.md",
            "--max-bytes",
            "15360",
            "--stats-json",
            "s.json",
            "--provider",
            "antigravity",
            "--agy-model",
            "gemini-4-hydrogen-medium",
        ]
    )
    assert ns_distill.command == "distill"
    assert ns_distill.inputs == ["a.md", "b.md"]
    assert ns_distill.max_bytes == 15360
    assert ns_distill.provider == "antigravity"
    assert ns_distill.agy_model == "gemini-4-hydrogen-medium"

    ns_run = parser.parse_args(
        [
            "lifecycle",
            "--conv-ids",
            "id1,id2",
            "--retire-self",
            "--export-dir",
            "exp",
            "--prepared-handoff",
            "HANDOFF.md",
            "--spawn-next",
            "--transfer-pin",
            "--next-title",
            "Next",
            "--next-model",
            "flash",
            "--cleanup",
            "delete",
            "--dry-run",
            "--ls-address",
            "127.0.0.1:5387",
            "--csrf-token",
            "tok",
            "--project-id",
            "proj1",
        ]
    )
    assert ns_run.command in ("run", "lifecycle")
    assert ns_run.retire_self is True
    assert ns_run.spawn_next is True
    assert ns_run.transfer_pin is True
    assert ns_run.dry_run is True
    assert ns_run.cleanup == "delete"


def test_mcp_config_declares_600s_timeout_and_version_is_0_2_3() -> None:
    from session_handoff import __version__

    mcp_cfg = json.loads((PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_cfg["mcpServers"]["handoff"]["timeoutSeconds"] == 600

    plugin_manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_manifest["version"] == "0.2.3"
    assert __version__ == "0.2.3"
    pyproject_text = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.2.3"' in pyproject_text
