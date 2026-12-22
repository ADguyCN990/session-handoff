"""Tests for persistent non-secret settings and API key resolution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from session_handoff.settings import (
    DEFAULT_AGY_EFFORT,
    DEFAULT_AGY_MODEL,
    DEFAULT_BASE_URL,
    DEFAULT_MAP_MODEL,
    DEFAULT_PROVIDER,
    DEFAULT_REDUCE_MODEL,
    clear_credentials,
    find_agy_cli,
    get_status,
    load_settings,
    mask_api_key,
    resolve_api_key,
    save_credentials,
    save_settings,
)


def test_load_defaults_when_no_settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLUGIN_DATA", str(tmp_path / "data"))
    fake_home = tmp_path / "home"
    (fake_home / "Desktop").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    settings = load_settings()
    assert settings.base_url == DEFAULT_BASE_URL
    assert settings.map_model == DEFAULT_MAP_MODEL
    assert settings.reduce_model == DEFAULT_REDUCE_MODEL
    assert settings.export_dir == str(fake_home / "Desktop" / "Antigravity_Exports")


def test_export_dir_falls_back_to_plugin_data_when_desktop_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    fake_home = tmp_path / "home_no_desktop"
    fake_home.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    settings = load_settings()
    assert settings.export_dir == str(data_dir / "exports")


def test_save_and_reload_settings_never_stores_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    monkeypatch.setenv("HANDOFF_API_KEY", "sk-super-secret-value-12345")

    updated = save_settings(
        base_url="https://api.example.com/v1",
        map_model="custom-chat",
        reduce_model="custom-reasoner",
        export_dir=str(tmp_path / "my_exports"),
    )
    assert updated.base_url == "https://api.example.com/v1"
    assert updated.map_model == "custom-chat"
    assert updated.reduce_model == "custom-reasoner"

    raw = (data_dir / "settings.json").read_text(encoding="utf-8")
    assert "sk-super-secret-value-12345" not in raw
    parsed = json.loads(raw)
    assert "api_key" not in parsed
    assert "HANDOFF_API_KEY" not in parsed

    reloaded = load_settings()
    assert reloaded == updated


def test_api_key_resolution_priority_and_status_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLUGIN_DATA", str(tmp_path))
    for var in ("HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    assert resolve_api_key() == (None, None)
    status_empty = get_status()
    assert status_empty["api_key_ready"] is False
    assert status_empty["api_key_env"] is None

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-only")
    assert resolve_api_key() == ("sk-openai-only", "OPENAI_API_KEY")

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-mid")
    assert resolve_api_key() == ("sk-deepseek-mid", "DEEPSEEK_API_KEY")

    monkeypatch.setenv("HANDOFF_API_KEY", "sk-handoff-top-secret")
    assert resolve_api_key() == ("sk-handoff-top-secret", "HANDOFF_API_KEY")

    status = get_status()
    assert status["api_key_ready"] is True
    assert status["api_key_env"] == "HANDOFF_API_KEY"
    # Must NEVER echo key plaintext anywhere in status payload
    serialized = json.dumps(status)
    assert "sk-handoff-top-secret" not in serialized
    assert "sk-deepseek" not in serialized
    assert "sk-openai" not in serialized


def test_v02_provider_defaults_and_credentials_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "plugin_data"
    monkeypatch.setenv("PLUGIN_DATA", str(data_dir))
    for var in ("HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    s = load_settings()
    assert s.provider == DEFAULT_PROVIDER == "antigravity"
    assert s.agy_model == DEFAULT_AGY_MODEL == "gemini-4-hydrogen-medium"
    assert s.agy_effort == DEFAULT_AGY_EFFORT == "medium"

    # Save API key to isolated credentials.json vault
    save_credentials("sk-vault-secret-9876abcd")
    cred_file = data_dir / "credentials.json"
    assert cred_file.exists()
    # settings.json must never contain the secret
    save_settings(provider="external", agy_model="", agy_effort="high")
    raw_settings = (data_dir / "settings.json").read_text(encoding="utf-8")
    assert "sk-vault-secret-9876abcd" not in raw_settings

    reloaded = load_settings()
    assert reloaded.provider == "external"
    assert reloaded.agy_model == ""
    assert reloaded.agy_effort == "high"

    # Vault key resolves when no env var is set
    assert resolve_api_key() == ("sk-vault-secret-9876abcd", "credentials.json")
    assert mask_api_key("sk-vault-secret-9876abcd") == "sk-••••abcd"
    assert mask_api_key("short") == "••••"
    assert mask_api_key(None) is None

    status = get_status()
    assert status["api_key_ready"] is True
    assert status["api_key_source"] == "credentials.json"
    assert status["api_key_masked"] == "sk-••••abcd"
    assert status["vault_key_saved"] is True
    assert status["env_override_active"] is False
    assert "sk-vault-secret-9876abcd" not in json.dumps(status)

    # Env var overrides vault key and reports env_override_active=True
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-override-zzzz")
    assert resolve_api_key() == ("sk-env-override-zzzz", "DEEPSEEK_API_KEY")
    status_override = get_status()
    assert status_override["env_override_active"] is True
    assert status_override["vault_key_saved"] is True
    assert "sk-env-override-zzzz" not in json.dumps(status_override)

    # Clear credentials removes vault key
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    clear_credentials()
    assert resolve_api_key() == (None, None)
    assert get_status()["vault_key_saved"] is False


def test_find_agy_cli_checks_env_path_and_common_install_locations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. AGY_CLI_PATH takes top priority when pointing to an existing file
    custom_bin = tmp_path / "custom_agy.exe"
    custom_bin.write_text("stub", encoding="utf-8")
    monkeypatch.setenv("AGY_CLI_PATH", str(custom_bin))
    monkeypatch.setattr("session_handoff.settings.shutil.which", lambda _name: None)
    assert find_agy_cli() == str(custom_bin)

    # 2. Falls back to shutil.which("agy") when AGY_CLI_PATH is unset/invalid
    monkeypatch.delenv("AGY_CLI_PATH", raising=False)
    monkeypatch.setattr("session_handoff.settings.shutil.which", lambda _name: "/usr/local/bin/agy")
    assert find_agy_cli() == "/usr/local/bin/agy"

    # 3. Falls back to well-known official install locations when not on PATH
    monkeypatch.setattr("session_handoff.settings.shutil.which", lambda _name: None)
    fake_local = tmp_path / "LocalAppData"
    win_agy = fake_local / "agy" / "bin" / "agy.exe"
    win_agy.parent.mkdir(parents=True)
    win_agy.write_text("stub", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "EmptyProfile"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "EmptyHome")

    found = find_agy_cli()
    assert found == str(win_agy)
