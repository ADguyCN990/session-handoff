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
    captured_cmd: list[str] = []
    captured_env: dict[str, str] = {}
    fake_proc = _FakeProcess(stdout="# Session Handoff\nClean output\n")

    async def fake_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        captured_cmd.extend(str(a) for a in args)
        captured_env.update(kwargs.get("env") or {})
        return fake_proc

    monkeypatch.setattr("session_handoff.distill.agy_provider.shutil.which", lambda _: "/usr/bin/agy")
    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)

    huge_prompt = "X" * 50_000 + "\n中文与emoji🚫"
    out = await run_agy_prompt(
        huge_prompt,
        agy_model="gemini-4-hydrogen-medium",
        agy_effort="medium",
    )
    assert out == "# Session Handoff\nClean output"
    assert captured_cmd == [
        "/usr/bin/agy",
        "--disable-slash-commands",
        "--output-format",
        "text",
        "--model",
        "gemini-4-hydrogen-medium",
        "--effort",
        "medium",
    ]
    # Prompt MUST be piped via stdin, NEVER stuffed into argv
    assert all(len(a) < 200 for a in captured_cmd)
    assert fake_proc.received_stdin == huge_prompt.encode("utf-8")
    assert captured_env.get("SESSION_HANDOFF_DISTILL_SUBPROCESS") == "1"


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
