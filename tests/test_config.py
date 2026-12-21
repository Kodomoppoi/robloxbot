"""Testes de carregamento e validação de configuração + overrides de .env."""

from __future__ import annotations

from pathlib import Path

import pytest

from robloxbot.core.config import load_settings


def test_load_default_example_settings() -> None:
    settings = load_settings(apply_env_overrides=False)
    assert settings.app.language == "pt-BR"
    assert settings.voice.stt.provider == "faster_whisper"
    assert settings.voice.tts.provider == "piper"
    assert settings.voice.tts.device == "cpu"
    assert settings.decision.device == "cpu"
    assert settings.budget.daily_usd_cap == 0.0
    assert settings.budget.allow_paid_providers is False
    assert settings.cloud.enabled is False


def test_env_overrides_apply_safely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "GEMINI_MODEL=gemini-3.5-flash-lite",
                "DAILY_USD_CAP=0.25",
                "CLOUD_ENABLED=true",
                "BRIDGE_PORT=9001",
                "GEMINI_API_KEY=fake-test-key",
            ]
        ),
        encoding="utf-8",
    )
    for key in ("GEMINI_MODEL", "DAILY_USD_CAP", "CLOUD_ENABLED", "BRIDGE_PORT", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    settings = load_settings(env_path=env_file, apply_env_overrides=True)
    assert settings.response.model == "gemini-3.5-flash-lite"
    assert settings.budget.daily_usd_cap == 0.25
    assert settings.cloud.enabled is True
    assert settings.bridge.port == 9001
    assert settings.has_gemini_api_key() is True
    assert "fake-test-key" not in repr(settings)


def test_negative_daily_cap_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DAILY_USD_CAP", "-1.0")
    with pytest.raises(ValueError, match="negativo"):
        load_settings(env_path=tmp_path / "missing.env", apply_env_overrides=True)


def test_invalid_bridge_port_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIDGE_PORT", "80")
    with pytest.raises(ValueError, match="BRIDGE_PORT"):
        load_settings(env_path=tmp_path / "missing.env", apply_env_overrides=True)
