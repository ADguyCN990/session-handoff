"""Tests for MCP stdio server: JSON-RPC handshake, stdout purity, and 3 handoff tools."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from session_handoff.distill.models import ChunkFactCard
from session_handoff.mcp_server import handle_tool_call


def _seed_jsonl(brain_dir: Path, conv_id: str) -> None:
    log_path = brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "created_at": "2026-12-20T12:00:00Z",
            "content": "<USER_REQUEST>Finalize port 127.0.0.1:18840 and fix src/app/main.py#L42</USER_REQUEST>",
        },
        {
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "created_at": "2026-12-20T12:01:00Z",
            "content": "Recorded src/app/main.py#L42 and port 127.0.0.1:18840.",
        },
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_mcp_stdio_subprocess_handshake_and_stdout_purity(tmp_path: Path) -> None:
    """Spawn real `session-handoff mcp` over stdio; verify every stdout line is valid JSON-RPC."""
    env = os.environ.copy()
    env["PLUGIN_DATA"] = str(tmp_path / "plugin_data")
    env["HANDOFF_API_KEY"] = "sk-mcp-secret-do-not-echo"

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "handoff_status", "arguments": {}}},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "handoff_configure",
                "arguments": {
                    "base_url": "https://api.deepseek.com",
                    "map_model": "deepseek-chat",
                    "reduce_model": "deepseek-reasoner",
                    "export_dir": str(tmp_path / "custom_exports"),
                },
            },
        },
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [sys.executable, "-m", "session_handoff.cli", "mcp"],
        input=stdin_payload,
        text=True,
        capture_output=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"

    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 4  # 4 requests with id; notification produces no response

    responses = [json.loads(ln) for ln in lines]
    # 1. initialize
    assert responses[0]["id"] == 1
    assert responses[0]["result"]["serverInfo"]["name"] == "session-handoff"

    # 2. tools/list
    assert responses[1]["id"] == 2
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert tool_names == {"handoff_prepare", "handoff_configure", "handoff_status"}

    # 3. handoff_status — must report ready=True and NEVER echo secret
    status_text = responses[2]["result"]["content"][0]["text"]
    assert "sk-mcp-secret-do-not-echo" not in status_text
    status_obj = json.loads(status_text)
    assert status_obj["api_key_ready"] is True
    assert status_obj["api_key_env"] == "HANDOFF_API_KEY"

    # 4. handoff_configure persisted to PLUGIN_DATA/settings.json
    cfg_obj = json.loads(responses[3]["result"]["content"][0]["text"])
    assert cfg_obj["configured_settings"]["export_dir"] == str(tmp_path / "custom_exports")
    assert (tmp_path / "plugin_data" / "settings.json").exists()


def test_mcp_stdio_subprocess_handles_utf8_chinese_and_emoji_on_windows_codepage(
    tmp_path: Path,
) -> None:
    """MCP stdout must emit valid UTF-8 JSON-RPC even with Chinese + 4-byte emoji without PYTHONUTF8."""
    env = os.environ.copy()
    env["PLUGIN_DATA"] = str(tmp_path / "plugin_data")
    env.pop("PYTHONUTF8", None)
    env["PYTHONIOENCODING"] = ""

    emoji_dir = str(tmp_path / "导出_🚫_🔎_exports")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "handoff_configure", "arguments": {"export_dir": emoji_dir}},
        },
    ]
    stdin_bytes = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")

    proc = subprocess.run(
        [sys.executable, "-m", "session_handoff.cli", "mcp"],
        input=stdin_bytes,
        capture_output=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr.decode('utf-8', errors='replace')}"
    stdout_text = proc.stdout.decode("utf-8")
    lines = [ln for ln in stdout_text.splitlines() if ln.strip()]
    assert len(lines) == 2
    parsed = json.loads(lines[1])
    cfg_payload = json.loads(parsed["result"]["content"][0]["text"])
    assert cfg_payload["configured_settings"]["export_dir"] == emoji_dir


@pytest.mark.asyncio
async def test_mcp_handoff_prepare_exports_distills_and_writes_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    export_dir = tmp_path / "exports"
    brain_dir = tmp_path / "brain"
    conv_id = "conv-mcp-prep-1"
    _seed_jsonl(brain_dir, conv_id)

    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    monkeypatch.setenv("HANDOFF_API_KEY", "sk-offline-test")

    async def fake_map(chunk, _cfg):
        return ChunkFactCard(
            session_index=chunk.session_index,
            chunk_index=chunk.chunk_index,
            timeline_label=chunk.timeline_label,
        ), 50, 20

    async def fake_reduce(prompt, model_name, _cfg):
        return (
            "# Session Handoff\n\n"
            "## 1. 当前定案与架构状态\n- Port `127.0.0.1:18840` active.\n\n"
            "## 5. 未修 Bug 与精确源码锚点\n- Fix `src/app/main.py#L42`.\n"
        ), 100, 40

    result = await handle_tool_call(
        "handoff_prepare",
        {
            "conversation_ids": [conv_id],
            "export_dir": str(export_dir),
            "max_bytes": 15360,
        },
        conversations_dir=tmp_path / "convs",
        brain_dir=brain_dir,
        map_runner=fake_map,
        reduce_runner=fake_reduce,
    )
    assert result["ok"] is True
    assert len(result["backups"]) == 1
    handoff_file = Path(result["handoff_path"])
    assert handoff_file.exists()
    assert handoff_file.parent == data_dir / "handoffs"
    assert Path(result["export_handoff_path"]).exists()
    assert result["stats"]["outputBytes"] <= 15360
