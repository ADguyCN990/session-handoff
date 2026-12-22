"""Non-secret persistent settings, isolated credentials.json vault, and API key resolution."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

ProviderType = Literal["antigravity", "external"]

DEFAULT_PROVIDER: ProviderType = "antigravity"
DEFAULT_AGY_MODEL = "gemini-4-hydrogen-medium"
DEFAULT_AGY_EFFORT = "medium"
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MAP_MODEL = "deepseek-chat"
DEFAULT_REDUCE_MODEL = "deepseek-reasoner"

VALID_PROVIDERS = ("antigravity", "external")
VALID_EFFORTS = ("", "none", "low", "medium", "high", "xhigh", "max")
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

    provider: ProviderType = DEFAULT_PROVIDER
    agy_model: str = DEFAULT_AGY_MODEL
    agy_effort: str = DEFAULT_AGY_EFFORT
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


def _credentials_file() -> Path:
    return get_plugin_data_dir() / "credentials.json"


def _normalize_provider(value: Any) -> ProviderType:
    s = str(value or "").strip().lower()
    if s in VALID_PROVIDERS:
        return s  # type: ignore[return-value]
    return DEFAULT_PROVIDER


def _normalize_effort(value: Any) -> str:
    s = str(value if value is not None else DEFAULT_AGY_EFFORT).strip().lower()
    if s == "default":
        return ""
    return s if s in VALID_EFFORTS else DEFAULT_AGY_EFFORT


def load_settings() -> HandoffSettings:
    """Load persisted non-secret settings, filling defaults for any missing fields."""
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
    agy_model = (
        str(raw["agy_model"]).strip()
        if "agy_model" in raw and raw["agy_model"] is not None
        else DEFAULT_AGY_MODEL
    )
    agy_effort = (
        _normalize_effort(raw["agy_effort"])
        if "agy_effort" in raw and raw["agy_effort"] is not None
        else DEFAULT_AGY_EFFORT
    )
    return HandoffSettings(
        provider=_normalize_provider(raw.get("provider")),
        agy_model=agy_model,
        agy_effort=agy_effort,
        base_url=str(raw.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        map_model=str(raw.get("map_model") or DEFAULT_MAP_MODEL).strip() or DEFAULT_MAP_MODEL,
        reduce_model=str(raw.get("reduce_model") or DEFAULT_REDUCE_MODEL).strip()
        or DEFAULT_REDUCE_MODEL,
        export_dir=export_dir,
    )


def save_settings(
    *,
    provider: str | None = None,
    agy_model: str | None = None,
    agy_effort: str | None = None,
    base_url: str | None = None,
    map_model: str | None = None,
    reduce_model: str | None = None,
    export_dir: str | None = None,
) -> HandoffSettings:
    """Persist non-secret preference updates atomically to ${PLUGIN_DATA}/settings.json."""
    current = load_settings()
    updated = HandoffSettings(
        provider=_normalize_provider(provider)
        if provider is not None and provider.strip()
        else current.provider,
        agy_model=agy_model.strip() if agy_model is not None else current.agy_model,
        agy_effort=_normalize_effort(agy_effort)
        if agy_effort is not None
        else current.agy_effort,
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


def load_vault_api_key() -> str | None:
    """Read API key from isolated ${PLUGIN_DATA}/credentials.json if present."""
    path = _credentials_file()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            key = str(data.get("api_key") or "").strip()
            if key and not (key.startswith("${") and key.endswith("}")):
                return key
    except (OSError, ValueError):
        return None
    return None


def save_credentials(api_key: str) -> None:
    """Persist API key into isolated ${PLUGIN_DATA}/credentials.json with 0600 permissions."""
    cleaned = api_key.strip()
    if not cleaned:
        clear_credentials()
        return
    path = _credentials_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    payload = json.dumps({"api_key": cleaned}, indent=2, ensure_ascii=False) + "\n"
    if os.name != "nt":
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
    else:
        tmp_path.write_text(payload, encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
    tmp_path.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def clear_credentials() -> None:
    """Remove stored API key from ${PLUGIN_DATA}/credentials.json."""
    path = _credentials_file()
    if path.exists():
        try:
            path.unlink()
        except OSError:
            path.write_text("{}\n", encoding="utf-8")


def mask_api_key(key: str | None) -> str | None:
    """Return a safe masked preview (e.g. 'sk-••••abcd'), never exposing plaintext."""
    if not key:
        return None
    s = key.strip()
    if not s:
        return None
    if len(s) >= 10:
        return f"{s[:3]}••••{s[-4:]}"
    return "••••"


def resolve_api_key() -> tuple[str | None, str | None]:
    """Return (api_key, source) honoring env vars first, then ${PLUGIN_DATA}/credentials.json."""
    for env_name in API_KEY_ENV_PRIORITY:
        val = os.environ.get(env_name, "").strip()
        if val and not (val.startswith("${") and val.endswith("}")):
            return val, env_name
    vault_key = load_vault_api_key()
    if vault_key:
        return vault_key, "credentials.json"
    return None, None


def _is_usable_executable(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        return True
    return os.access(path, os.X_OK)


def find_agy_cli() -> str | None:
    """Locate official `agy` CLI binary via AGY_CLI_PATH, PATH, or common install locations."""
    env_override = os.environ.get("AGY_CLI_PATH", "").strip()
    if env_override:
        p = Path(env_override).expanduser()
        if _is_usable_executable(p):
            return str(p)

    on_path = shutil.which("agy")
    if on_path:
        return on_path

    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "agy" / "bin" / "agy.exe")
    user_profile = os.environ.get("USERPROFILE", "").strip()
    if user_profile:
        candidates.append(Path(user_profile) / ".agy" / "bin" / "agy.exe")

    home = Path.home()
    candidates.extend(
        [
            home / ".agy" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy",
            Path("/opt/homebrew/bin/agy"),
            Path("/usr/local/bin/agy"),
        ]
    )
    for cand in candidates:
        if _is_usable_executable(cand):
            return str(cand)
    return None


def get_status() -> dict[str, Any]:
    """Return effective non-secret config, agy readiness, and masked API key status (NEVER plaintext)."""
    settings = load_settings()
    key, key_source = resolve_api_key()
    vault_saved = bool(load_vault_api_key())
    env_override = bool(key_source and key_source != "credentials.json")
    agy_path = find_agy_cli()
    return {
        "configured_settings": settings.model_dump(),
        "api_key_ready": bool(key),
        "api_key_env": key_source,
        "api_key_source": key_source,
        "api_key_masked": mask_api_key(key),
        "vault_key_saved": vault_saved,
        "env_override_active": env_override,
        "agy_cli_ready": bool(agy_path),
        "agy_cli_path": agy_path,
        "plugin_data_dir": str(get_plugin_data_dir()),
    }
