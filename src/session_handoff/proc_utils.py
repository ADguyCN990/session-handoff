"""Cross-platform stealth subprocess helpers (zero flashing console windows on Windows)."""

from __future__ import annotations

import os
import subprocess
from typing import Any


def windows_no_window_kwargs(*, detached: bool = False) -> dict[str, Any]:
    """Return platform-appropriate subprocess kwargs preventing any Windows console flash.

    On Windows, NEVER mix DETACHED_PROCESS with CREATE_NO_WINDOW: Win32 ignores
    CREATE_NO_WINDOW when DETACHED_PROCESS is set, causing child processes to flash
    a console window. Use CREATE_NO_WINDOW alone, or CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    for detached background workers.
    """
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        if detached:
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        return {"creationflags": flags}
    if detached:
        return {"start_new_session": True}
    return {}
