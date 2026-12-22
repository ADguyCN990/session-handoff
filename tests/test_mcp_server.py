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
    tools_by_name = {t["name"]: t for t in responses[1]["result"]["tools"]}
    assert set(tools_by_name.keys()) == {
        "handoff_prepare",
        "handoff_finalize",
        "handoff_configure",
        "handoff_status",
        "handoff_open_settings",
        "handoff_app_save_config",
        "handoff_app_test_provider",
    }
    assert tools_by_name["handoff_open_settings"]["_meta"]["ui"]["resourceUri"] == "ui://session-handoff/settings.html"
    entrypoints = tools_by_name["handoff_open_settings"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
    assert {e["type"] for e in entrypoints} == {"aux_pane", "global"}
    assert tools_by_name["handoff_app_save_config"]["_meta"]["ui"]["visibility"] == ["app"]
    assert tools_by_name["handoff_app_test_provider"]["_meta"]["ui"]["visibility"] == ["app"]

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

    # Companion *_stats.json must be written automatically in both handoffs_dir and export_dir
    stats_file = Path(result["stats_path"])
    export_stats_file = Path(result["export_stats_path"])
    assert stats_file.exists()
    assert stats_file.name.endswith("_stats.json")
    assert export_stats_file.exists()
    assert export_stats_file.name.endswith("_stats.json")
    stats_payload = json.loads(stats_file.read_text(encoding="utf-8"))
    for key in ("elapsedSec", "apiCalls", "promptTokens", "completionTokens", "provider", "inputBytes", "outputBytes"):
        assert key in stats_payload


def test_mcp_app_resources_open_settings_and_app_only_save(tmp_path: Path) -> None:
    """Verify resources/list, resources/read, handoff_open_settings({}), and APP_ONLY save/clear over stdio."""
    env = os.environ.copy()
    env["PLUGIN_DATA"] = str(tmp_path / "plugin_data")
    for var in ("HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
        env.pop(var, None)

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "resources/read",
            "params": {"uri": "ui://session-handoff/settings.html"},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "handoff_open_settings", "arguments": {}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "handoff_app_save_config",
                "arguments": {
                    "provider": "external",
                    "base_url": "https://api.deepseek.com",
                    "api_key": "sk-app-only-vault-secret-9999",
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "handoff_app_save_config",
                "arguments": {"clear_api_key": True, "provider": "antigravity"},
            },
        },
    ]
    stdin_bytes = ("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8")

    proc = subprocess.run(
        [sys.executable, "-m", "session_handoff.cli", "mcp"],
        input=stdin_bytes,
        capture_output=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr.decode('utf-8', errors='replace')}"
    resps = [json.loads(ln) for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert len(resps) == 6

    # 1. initialize declares resources capability
    assert "resources" in resps[0]["result"]["capabilities"]

    # 2. resources/list exposes ui://session-handoff/settings.html
    resources = resps[1]["result"]["resources"]
    assert len(resources) == 1
    assert resources[0]["uri"] == "ui://session-handoff/settings.html"
    assert resources[0]["mimeType"] == "text/html;profile=mcp-app"

    # 3. resources/read returns self-contained HTML
    html_item = resps[2]["result"]["contents"][0]
    assert html_item["mimeType"] == "text/html;profile=mcp-app"
    assert "<!DOCTYPE html>" in html_item["text"]
    assert "handoff_app_save_config" in html_item["text"]

    # 4. handoff_open_settings({}) returns content + structuredContent
    open_res = resps[3]["result"]
    assert open_res["structuredContent"]["configured_settings"]["provider"] == "antigravity"
    assert len(open_res["content"]) >= 1

    # 5. handoff_app_save_config persists credentials.json and NEVER echoes secret
    save_raw = json.dumps(resps[4])
    assert "sk-app-only-vault-secret-9999" not in save_raw
    save_sc = resps[4]["result"]["structuredContent"]
    assert save_sc["configured_settings"]["provider"] == "external"
    assert save_sc["api_key_ready"] is True
    assert save_sc["vault_key_saved"] is True
    assert save_sc["api_key_masked"] == "sk-••••9999"

    # 6. clear_api_key removes vault key and switches back to antigravity
    clear_sc = resps[5]["result"]["structuredContent"]
    assert clear_sc["configured_settings"]["provider"] == "antigravity"
    assert clear_sc["vault_key_saved"] is False
    assert clear_sc["api_key_ready"] is False
    assert not (tmp_path / "plugin_data" / "credentials.json").exists()


@pytest.mark.asyncio
async def test_mcp_app_test_provider_external_and_antigravity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    monkeypatch.setenv("PLUGIN_DATA", str(tmp_path / "plugin_data"))

    class ModelsHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            auth = self.headers.get("Authorization", "")
            if self.path.endswith("/models") and auth == "Bearer sk-good-key-1234":
                body = json.dumps({"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                body = b'{"error":"unauthorized"}'
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ModelsHandler)
    host, port = srv.server_address
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        ok_res = await handle_tool_call(
            "handoff_app_test_provider",
            {"provider": "external", "base_url": f"http://{host}:{port}", "api_key": "sk-good-key-1234"},
        )
        assert ok_res["ok"] is True
        assert ok_res["model_count"] == 2
        assert "sk-good-key-1234" not in json.dumps(ok_res)

        bad_res = await handle_tool_call(
            "handoff_app_test_provider",
            {"provider": "external", "base_url": f"http://{host}:{port}", "api_key": "sk-bad-secret"},
        )
        assert bad_res["ok"] is False
        assert "sk-bad-secret" not in json.dumps(bad_res)

        # Malformed header value (non-HTTPError ValueError) must also redact api_key
        malformed_res = await handle_tool_call(
            "handoff_app_test_provider",
            {"provider": "external", "base_url": f"http://{host}:{port}", "api_key": "sk-newline\r\nsecret"},
        )
        assert malformed_res["ok"] is False
        assert "sk-newline" not in json.dumps(malformed_res)
    finally:
        srv.shutdown()
        srv.server_close()

    # Antigravity CLI connectivity test (mocked subprocess)
    class _FakeVerProc:
        returncode = 0

        async def communicate(self):
            return b"1.6.1\n", b""

    async def fake_exec(*args, **kwargs):
        return _FakeVerProc()

    monkeypatch.setattr("session_handoff.mcp_server.find_agy_cli", lambda: "/usr/bin/agy")
    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    agy_res = await handle_tool_call("handoff_app_test_provider", {"provider": "antigravity"})
    assert agy_res["ok"] is True
    assert agy_res["provider"] == "antigravity"
    assert "1.6.1" in agy_res["detail"]


def test_mcp_tool_schemas_never_contain_empty_string_in_any_enum() -> None:
    """Gemini rejects JSON Schema enum arrays containing '' with HTTP 400."""
    from session_handoff.mcp_server import MCP_TOOLS

    def _walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            if "enum" in node and isinstance(node["enum"], list):
                assert "" not in node["enum"], f"Empty string found in enum at {path}"
            for k, v in node.items():
                _walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    for tool in MCP_TOOLS:
        _walk(tool.get("inputSchema", {}), tool["name"])


@pytest.mark.asyncio
async def test_handoff_configure_maps_default_effort_to_empty_string(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLUGIN_DATA", str(tmp_path / "plugin_data"))
    res = await handle_tool_call("handoff_configure", {"agy_effort": "default"})
    assert res["ok"] is True
    assert res["configured_settings"]["agy_effort"] == ""


@pytest.mark.asyncio
async def test_mcp_handoff_prepare_l2_auto_falls_back_to_external_when_agy_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    export_dir = tmp_path / "exports"
    brain_dir = tmp_path / "brain"
    conv_id = "conv-l2-fallback"
    _seed_jsonl(brain_dir, conv_id)

    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    monkeypatch.setenv("HANDOFF_API_KEY", "sk-fallback-test-key")
    monkeypatch.setattr("session_handoff.mcp_server.find_agy_cli", lambda: None)

    async def fake_map(chunk, _cfg):
        return ChunkFactCard(
            session_index=chunk.session_index,
            chunk_index=chunk.chunk_index,
            timeline_label=chunk.timeline_label,
        ), 30, 15

    async def fake_reduce(_prompt, _model, _cfg):
        return (
            "# Session Handoff\n\n"
            "- Port `127.0.0.1:18840`\n"
            "- Fix `src/app/main.py#L42`\n",
            80,
            30,
        )

    res = await handle_tool_call(
        "handoff_prepare",
        {"conversation_ids": [conv_id], "export_dir": str(export_dir)},
        conversations_dir=tmp_path / "convs",
        brain_dir=brain_dir,
        map_runner=fake_map,
        reduce_runner=fake_reduce,
    )
    assert res["ok"] is True
    assert res["mode"] == "completed"
    assert res["provider"] == "external"
    assert res["fallback_reason"] == "agy_cli_not_found"
    assert res["stats"]["fallbackReason"] == "agy_cli_not_found"


@pytest.mark.asyncio
async def test_mcp_handoff_prepare_explicit_antigravity_errors_when_agy_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLUGIN_DATA", str(tmp_path / "plugin_data"))
    monkeypatch.setenv("HANDOFF_API_KEY", "sk-test-no-fallback")
    monkeypatch.setattr("session_handoff.mcp_server.find_agy_cli", lambda: None)

    res = await handle_tool_call(
        "handoff_prepare",
        {"conversation_ids": ["conv-1"], "provider": "antigravity"},
        conversations_dir=tmp_path / "convs",
        brain_dir=tmp_path / "brain",
    )
    assert res["ok"] is False
    assert "agy" in res["error"].lower()


@pytest.mark.asyncio
async def test_mcp_handoff_prepare_l3_host_distill_required_and_finalize_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    export_dir = tmp_path / "exports"
    brain_dir = tmp_path / "brain"
    conv_id = "conv-l3-host-only"
    _seed_jsonl(brain_dir, conv_id)

    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    for var in ("HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("session_handoff.mcp_server.find_agy_cli", lambda: None)

    prep = await handle_tool_call(
        "handoff_prepare",
        {"conversation_ids": [conv_id], "export_dir": str(export_dir), "max_bytes": 15360},
        conversations_dir=tmp_path / "convs",
        brain_dir=brain_dir,
    )
    assert prep["ok"] is True
    assert prep["mode"] == "host_distill_required"
    assert len(prep["backups"]) == 1
    bundle_dir = Path(prep["bundle_dir"])
    prompt_path = Path(prep["distill_prompt_path"])
    assert bundle_dir.exists()
    assert (bundle_dir / "bundle.json").exists()
    assert prompt_path.exists()
    assert "127.0.0.1:18840" in prompt_path.read_text(encoding="utf-8")

    # 1) handoff_finalize blocks when required tail entities are missing and allow_missing_entities=False
    bad_fin = await handle_tool_call(
        "handoff_finalize",
        {
            "draft_markdown": "# Session Handoff\nIncomplete draft without entities.",
            "bundle_dir": str(bundle_dir),
            "export_dir": str(export_dir),
            "max_bytes": 15360,
        },
    )
    assert bad_fin["ok"] is False
    assert len(bad_fin["missing_tail_entities"]) >= 1

    # 2) handoff_finalize succeeds when draft contains required entities and writes HANDOFF.md + *_stats.json
    good_fin = await handle_tool_call(
        "handoff_finalize",
        {
            "draft_markdown": (
                "# Session Handoff\n\n"
                "## 1. Active State\n- Port `127.0.0.1:18840`\n"
                "## 2. Anchor\n- Fix `src/app/main.py#L42`\n"
            ),
            "bundle_dir": str(bundle_dir),
            "export_dir": str(export_dir),
            "max_bytes": 15360,
        },
    )
    assert good_fin["ok"] is True
    assert good_fin["provider"] == "host_subagent"
    assert Path(good_fin["handoff_path"]).exists()
    assert Path(good_fin["export_handoff_path"]).exists()
    stats_file = Path(good_fin["stats_path"])
    assert stats_file.exists()
    stats_data = json.loads(stats_file.read_text(encoding="utf-8"))
    assert stats_data["provider"] == "host_subagent"
    assert stats_data["outputBytes"] <= 15360
