#!/usr/bin/env python3
"""Non-blocking, 24h-throttled SessionStart auto-update hook for session-handoff."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

THROTTLE_SECONDS = 86_400  # 24 hours


def _plugin_root() -> Path:
    env_root = os.environ.get("PLUGIN_ROOT", "").strip()
    if env_root:
        return Path(env_root)
    return Path(__file__).resolve().parent.parent


def _plugin_data() -> Path:
    env_data = os.environ.get("PLUGIN_DATA", "").strip()
    if env_data:
        return Path(env_data)
    return Path.home() / ".gemini" / "config" / "plugin-data" / "session-handoff"


def _log(data_dir: Path, message: str) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        log_file = data_dir / "auto_update.log"
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except OSError:
        pass


def _run_worker(root: Path, data_dir: Path) -> int:
    try:
        git_dir = root / ".git"
        if git_dir.exists():
            remote = subprocess.run(
                ["git", "-C", str(root), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if remote.returncode == 0 and remote.stdout.strip():
                status = subprocess.run(
                    ["git", "-C", str(root), "status", "--porcelain"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if status.returncode == 0 and not status.stdout.strip():
                    fetch = subprocess.run(
                        ["git", "-C", str(root), "fetch", "--quiet", "origin"],
                        capture_output=True,
                        text=True,
                        timeout=45,
                        check=False,
                    )
                    if fetch.returncode == 0:
                        subprocess.run(
                            [
                                "git",
                                "-C",
                                str(root),
                                "merge",
                                "--ff-only",
                                "--quiet",
                                "FETCH_HEAD",
                            ],
                            capture_output=True,
                            text=True,
                            timeout=30,
                            check=False,
                        )
        subprocess.run(
            ["uv", "sync", "--quiet", "--project", str(root)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        _log(data_dir, "Background auto-update check completed.")
    except Exception as exc:  # noqa: BLE001
        _log(data_dir, f"Background auto-update error: {exc}")
    return 0


def _spawn_detached_worker(script_path: Path, root: Path, data_dir: Path) -> None:
    if os.environ.get("SESSION_HANDOFF_SKIP_BG_SPAWN") == "1":
        return

    cmd = [sys.executable, str(script_path), "--worker"]
    env = os.environ.copy()
    env["PLUGIN_ROOT"] = str(root)
    env["PLUGIN_DATA"] = str(data_dir)

    kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        kwargs["creationflags"] = creationflags
    else:
        kwargs["start_new_session"] = True

    try:
        subprocess.Popen(cmd, **kwargs)  # type: ignore[arg-type]
    except OSError as exc:
        _log(data_dir, f"Failed to spawn detached updater: {exc}")


def _should_check(state_file: Path, now: float) -> bool:
    if not state_file.exists():
        return True
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        last_ts = float(data.get("last_checked_ts", 0))
        return (now - last_ts) >= THROTTLE_SECONDS
    except (OSError, ValueError, TypeError):
        return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--worker", action="store_true")
    args, _ = parser.parse_known_args(argv)

    root = _plugin_root()
    data_dir = _plugin_data()

    if args.worker:
        return _run_worker(root, data_dir)

    # Never run update work inside a nested `agy` distillation subprocess
    if os.environ.get("SESSION_HANDOFF_DISTILL_SUBPROCESS") == "1":
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0

    # Consume stdin safely without blocking if empty
    try:
        if not sys.stdin.isatty():
            sys.stdin.read()
    except OSError:
        pass

    now = time.time()
    state_file = data_dir / "update_state.json"
    if _should_check(state_file, now):
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            state_file.write_text(
                json.dumps({"last_checked_ts": now}, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass
        _spawn_detached_worker(Path(__file__).resolve(), root, data_dir)

    # Strict protojson hook contract: emit empty JSON object
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
