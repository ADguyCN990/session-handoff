"""Non-secret persistent settings and API key resolution for session-handoff."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MAP_MODEL = "deepseek-chat"
DEFAULT_REDUCE_MODEL = "deepseek-reasoner"

API_KEY_ENV_PRIORITY = ("HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")


def get_plugin_data_dir() -> Path:
    """Return persistent plugin data directory (cross-platform)."""
    env_dir = os.environ.get("PLUGIN_DATA", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".gemini" / "config" / "plugin-data" / "session-handoff"


def default_export_dir() -> Path:
    """Default to ~/Desktop/Antigravity_Exports when Desktop exists, else PLUGIN_DATA/exports."""
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        return desktop / "Antigravity_Exports"
    return get_plugin_data_dir() / "exports"


class HandoffSettings(BaseModel):
    """Non-secret user preferences persisted in ${PLUGIN_DATA}/settings.json."""

    base_url: str = DEFAULT_BASE_URL
    map_model: str = DEFAULT_MAP_MODEL
    reduce_model: str = DEFAULT_REDUCE_MODEL
    export_dir: str = ""

    def resolved_export_dir(self) -> Path:
        if self.export_dir.strip():
            return Path(self.export_dir).expanduser()
        return default_export_dir()


def _settings_file() -> Path:
    return get_plugin_data_dir() / "settings.json"


def load_settings() -> HandoffSettings:
    """Load persisted settings, filling defaults for any missing fields."""
    path = _settings_file()
    raw: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, ValueError):
            raw = {}

    export_dir = str(raw.get("export_dir") or "").strip() or str(default_export_dir())
    return HandoffSettings(
        base_url=str(raw.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        map_model=str(raw.get("map_model") or DEFAULT_MAP_MODEL).strip() or DEFAULT_MAP_MODEL,
        reduce_model=str(raw.get("reduce_model") or DEFAULT_REDUCE_MODEL).strip()
        or DEFAULT_REDUCE_MODEL,
        export_dir=export_dir,
    )


def save_settings(
    *,
    base_url: str | None = None,
    map_model: str | None = None,
    reduce_model: str | None = None,
    export_dir: str | None = None,
) -> HandoffSettings:
    """Persist non-secret preference updates atomically to ${PLUGIN_DATA}/settings.json."""
    current = load_settings()
    updated = HandoffSettings(
        base_url=base_url.strip() if base_url is not None and base_url.strip() else current.base_url,
        map_model=map_model.strip()
        if map_model is not None and map_model.strip()
        else current.map_model,
        reduce_model=reduce_model.strip()
        if reduce_model is not None and reduce_model.strip()
        else current.reduce_model,
        export_dir=export_dir.strip()
        if export_dir is not None and export_dir.strip()
        else current.export_dir,
    )
    path = _settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(updated.model_dump(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(path)
    return updated


def resolve_api_key() -> tuple[str | None, str | None]:
    """Return (api_key, env_var_name) honoring HANDOFF_API_KEY > DEEPSEEK_API_KEY > OPENAI_API_KEY."""
    for env_name in API_KEY_ENV_PRIORITY:
        val = os.environ.get(env_name, "").strip()
        if val and not (val.startswith("${") and val.endswith("}")):
            return val, env_name
    return None, None


def get_status() -> dict[str, Any]:
    """Return effective non-secret config and API key readiness (NEVER echoes key plaintext)."""
    settings = load_settings()
    key, key_env = resolve_api_key()
    return {
        "configured_settings": settings.model_dump(),
        "api_key_ready": bool(key),
        "api_key_env": key_env,
        "plugin_data_dir": str(get_plugin_data_dir()),
    }
