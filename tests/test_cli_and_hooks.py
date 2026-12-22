"""Tests for hooks/auto_update.py and CLI entry points."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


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
