"""Offline tests for Antigravity native provider (official `agy` stdin pipe) and dual-engine tuning."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.fixtures.synthetic_sessions import SESSION_1_MD, SESSION_2_MD
from session_handoff.distill.agy_provider import AgyCliError, run_agy_prompt
from session_handoff.distill.pipeline import DistillConfig, distill_sessions
from session_handoff.distill.stage3_reduce import REDUCE_SYSTEM_PROMPT


class _FakeProcess:
    def __init__(self, stdout: str, stderr: str = "", returncode: int = 0) -> None:
        self._stdout = stdout.encode("utf-8")
        self._stderr = stderr.encode("utf-8")
        self.returncode = returncode
        self.received_stdin: bytes | None = None

    async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:  # noqa: A002
        self.received_stdin = input
        return self._stdout, self._stderr

    def kill(self) -> None:
        pass

    async def wait(self) -> int:
        return self.returncode


@pytest.mark.asyncio
async def test_run_agy_prompt_sends_prompt_via_stdin_never_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import subprocess

    captured_cmd: list[str] = []
    captured_env: dict[str, str] = {}
    captured_kwargs: dict[str, Any] = {}
    json_envelope = json.dumps(
        {
            "conversation_id": "temp-headless-conv-99",
            "status": "SUCCESS",
            "response": "# Session Handoff\nClean output\n",
            "usage": {"input_tokens": 1234, "output_tokens": 56},
        }
    )
    fake_proc = _FakeProcess(stdout=json_envelope)
    cleaned_ids: list[str] = []

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        captured_cmd.extend(str(a) for a in args)
        captured_env.update(kwargs.get("env") or {})
        captured_kwargs.update(kwargs)
        return fake_proc

    monkeypatch.setattr("session_handoff.distill.agy_provider.shutil.which", lambda _: "/usr/bin/agy")
    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    monkeypatch.setattr(
        "session_handoff.distill.agy_provider._cleanup_temp_headless_conversation",
        lambda cid, protected_ids=(): cleaned_ids.append(cid) or True,
    )

    huge_prompt = "X" * 50_000 + "\n中文与emoji🚫"
    res = await run_agy_prompt(
        huge_prompt,
        agy_model="gemini-4-hydrogen-medium",
        agy_effort="medium",
    )
    assert res.text == "# Session Handoff\nClean output"
    assert res.input_tokens == 1234
    assert res.output_tokens == 56
    assert res.temp_conversation_id == "temp-headless-conv-99"
    assert cleaned_ids == ["temp-headless-conv-99"]
    assert captured_cmd == [
        "/usr/bin/agy",
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--model",
        "gemini-4-hydrogen-medium",
        "--effort",
        "medium",
    ]
    # Prompt MUST be piped via stdin, NEVER stuffed into argv
    assert all(len(a) < 200 for a in captured_cmd)
    assert fake_proc.received_stdin == huge_prompt.encode("utf-8")
    assert captured_env.get("SESSION_HANDOFF_DISTILL_SUBPROCESS") == "1"
    if os.name == "nt":
        flags = captured_kwargs.get("creationflags", 0)
        assert flags & subprocess.CREATE_NO_WINDOW
        assert not (flags & subprocess.DETACHED_PROCESS)


@pytest.mark.asyncio
async def test_run_agy_prompt_raises_on_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_proc = _FakeProcess(stdout="", stderr="auth expired", returncode=1)

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        return fake_proc

    monkeypatch.setattr("session_handoff.distill.agy_provider.shutil.which", lambda _: "agy.exe")
    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    with pytest.raises(AgyCliError, match="auth expired"):
        await run_agy_prompt("hello")


@pytest.mark.asyncio
async def test_antigravity_single_pass_under_240k_and_provenance() -> None:
    calls: list[str] = []

    async def fake_agy_runner(prompt: str, cfg: DistillConfig) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            # Deliberately omit commit 9f8e7d6 to prove Stage-4 Provenance runs via agy
            return (
                "# Session Handoff\n\n"
                "## 1. 当前定案与架构状态\n"
                "- SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`, `--strict-wal`).\n\n"
                "## 2. 🚫 已推翻废案墓碑（严禁复活）\n"
                "- PostgreSQL & DuckDB overturned.\n\n"
                "## 4. 关键参数、端口、目录与红线\n"
                "- Local metrics server `127.0.0.1:18840`.\n\n"
                "## 5. 未修 Bug 与精确源码锚点\n"
                "- Shutdown race in `src/aurora/worker_pool.py#L214-L238`.\n"
            )
        return "- Verified commit `9f8e7d6` on `feat/sqlite-wal-engine`."

    cfg = DistillConfig(
        provider="antigravity",
        agy_model="gemini-4-hydrogen-medium",
        agy_effort="medium",
        max_bytes=15360,
        agy_single_pass_chars=240_000,
    )
    md, stats = await distill_sessions(
        [("s1.md", SESSION_1_MD), ("s2.md", SESSION_2_MD)],
        config=cfg,
        agy_runner=fake_agy_runner,
    )

    # 1 single-pass global arbitration call + 1 provenance supplement call
    assert len(calls) == 2
    assert stats.provider == "antigravity"
    assert stats.apiCalls == 2
    assert stats.estimatedCostCny == 0.0
    assert stats.provenanceSupplemented is True
    assert "9f8e7d6" in md
    assert "src/aurora/worker_pool.py#L214-L238" in md
    assert len(md.encode("utf-8")) <= 15360


@pytest.mark.asyncio
async def test_antigravity_large_window_chunked_path_when_over_threshold() -> None:
    calls: list[str] = []

    async def fake_agy_runner(prompt: str, cfg: DistillConfig) -> str:
        calls.append(prompt)
        if "EXTRACT_CHUNK_FACT_CARD" in prompt:
            return json.dumps(
                {
                    "session_index": 1,
                    "chunk_index": 1,
                    "timeline_label": "[Session #1 / Chunk #1]",
                    "decisions": [],
                    "metrics_and_thresholds": ["VENDORX_MAX_RPM=120"],
                    "deleted_baggage": ["src/aurora/legacy_pg_adapter.py"],
                    "open_bugs": [],
                    "constraints_and_redlines": [],
                }
            )
        return (
            "# Session Handoff\n\n"
            "## 1. 当前定案与架构状态\n- SQLite WAL (`9f8e7d6`, `127.0.0.1:18840`).\n\n"
            "## 2. 🚫 已推翻废案墓碑（严禁复活）\n- PostgreSQL / DuckDB.\n\n"
            "## 5. 未修 Bug 与精确源码锚点\n- `src/aurora/worker_pool.py#L214-L238`.\n"
        )

    cfg = DistillConfig(
        provider="antigravity",
        agy_single_pass_chars=500,  # Force chunked path on synthetic fixtures
        agy_chunk_chars=1500,
        tail_passthrough_bytes=1200,
    )
    md, stats = await distill_sessions(
        [("s1.md", SESSION_1_MD), ("s2.md", SESSION_2_MD)],
        config=cfg,
        agy_runner=fake_agy_runner,
    )

    assert len(calls) >= 2  # At least 1 Map + 1 Reduce
    assert stats.provider == "antigravity"
    assert "src/aurora/worker_pool.py#L214-L238" in md


def test_external_default_chunk_size_and_shared_reduce_prompt_enhancements() -> None:
    cfg = DistillConfig(api_key="sk-test")
    assert 30_000 <= cfg.chunk_target_chars <= 38_000
    assert "exit code" in REDUCE_SYSTEM_PROMPT.lower()
    assert "status code" in REDUCE_SYSTEM_PROMPT.lower()
    assert "dependency" in REDUCE_SYSTEM_PROMPT.lower()
    assert "threshold" in REDUCE_SYSTEM_PROMPT.lower()


def test_windows_no_window_kwargs_never_mixes_detached_process(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from session_handoff.proc_utils import windows_no_window_kwargs

    monkeypatch.setattr("session_handoff.proc_utils.os.name", "nt")
    normal = windows_no_window_kwargs(detached=False)
    detached = windows_no_window_kwargs(detached=True)
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    detached_process = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

    assert normal["creationflags"] & create_no_window
    assert not (normal["creationflags"] & detached_process)
    assert detached["creationflags"] & create_no_window
    assert detached["creationflags"] & new_group
    assert not (detached["creationflags"] & detached_process)
