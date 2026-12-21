"""Leitura validada de settings.yaml + overrides de .env (sem vazar segredos)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppInfo(_Base):
    name: str = "Roblox Autonomous Bot"
    language: str = "pt-BR"
    persona_file: str = "config/personas/default.yaml"
    obsidian_personas_dir: str = ""
    log_dir: str = "logs"


class STTSettings(_Base):
    provider: str = "faster_whisper"
    model_size: str = "small"
    device: Literal["cpu", "cuda", "auto"] = "auto"
    mode: Literal["push_to_talk", "vad"] = "push_to_talk"


class TTSSettings(_Base):
    provider: str = "piper"
    voice: str = "pt_BR-faber-medium"
    device: Literal["cpu", "cuda", "auto"] = "cpu"


class VoiceSettings(_Base):
    stt: STTSettings = Field(default_factory=STTSettings)
    tts: TTSSettings = Field(default_factory=TTSSettings)


class DecisionSettings(_Base):
    provider: Literal["rule", "laya", "gliner", "gemini_decision"] = "rule"
    fallback_provider: str = "rule"
    device: Literal["cpu", "cuda"] = "cpu"
    fast_path_enabled: bool = True
    cache_confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    max_cache_entries: int = Field(default=128, ge=0, le=2048)


class ResponseSettings(_Base):
    provider: Literal["gemini", "ollama", "local_stub"] = "gemini"
    model: str = "gemini-3.1-flash-lite"
    fallback_provider: str = "local_stub"
    short_memory_turns: int = Field(default=8, ge=0, le=100)


class BudgetSettings(_Base):
    daily_usd_cap: float = Field(default=0.0, ge=0.0)
    daily_token_limit: int = Field(default=50000, ge=0)
    allow_paid_providers: bool = False
    usage_log_file: str = "logs/usage.jsonl"


class CloudSettings(_Base):
    enabled: bool = False
    worker_url: str = ""
    timeout_sec: float = Field(default=15.0, ge=1.0, le=120.0)


class BridgeSettings(_Base):
    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=1024, le=65535)
    poll_interval_sec: float = Field(default=0.3, ge=0.05, le=5.0)


class AppSettings(_Base):
    app: AppInfo = Field(default_factory=AppInfo)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    decision: DecisionSettings = Field(default_factory=DecisionSettings)
    response: ResponseSettings = Field(default_factory=ResponseSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    cloud: CloudSettings = Field(default_factory=CloudSettings)
    bridge: BridgeSettings = Field(default_factory=BridgeSettings)
    _gemini_api_key_present: bool = PrivateAttr(default=False)

    def has_gemini_api_key(self) -> bool:
        """Indica apenas presença da chave no ambiente/.env, sem jamais expor o valor."""
        return self._gemini_api_key_present or bool(os.getenv("GEMINI_API_KEY", "").strip())


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "sim"}


def resolve_project_root(start: Path | None = None) -> Path:
    """Encontra a raiz do repositório procurando pyproject.toml."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return current


def load_settings(
    config_path: Path | None = None,
    *,
    env_path: Path | None = None,
    apply_env_overrides: bool = True,
) -> AppSettings:
    """Carrega settings.yaml (ou settings.example.yaml) e aplica overrides seguros de .env."""
    root = resolve_project_root()

    env_values: dict[str, str | None] = {}
    if env_path is not None:
        if env_path.is_file():
            env_values = dotenv_values(env_path)
    else:
        default_env = root / ".env"
        if default_env.is_file():
            env_values = dotenv_values(default_env)

    def _get_env(key: str) -> str:
        # Variáveis explícitas do processo têm precedência sobre o arquivo .env.
        val = os.getenv(key)
        if val is not None and val.strip() != "":
            return val.strip()
        file_val = env_values.get(key)
        return file_val.strip() if isinstance(file_val, str) else ""

    yaml_path: Path | None = config_path
    if yaml_path is None:
        local_cfg = root / "config" / "settings.yaml"
        example_cfg = root / "config" / "settings.example.yaml"
        yaml_path = local_cfg if local_cfg.is_file() else example_cfg

    raw_data: dict = {}
    if yaml_path and yaml_path.is_file():
        loaded = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        if loaded is not None:
            if not isinstance(loaded, dict):
                raise ValueError(f"Arquivo de configuração inválido (esperado dict): {yaml_path}")
            raw_data = loaded

    settings = AppSettings.model_validate(raw_data)
    settings._gemini_api_key_present = bool(_get_env("GEMINI_API_KEY"))

    if apply_env_overrides:
        env_model = _get_env("GEMINI_MODEL")
        if env_model:
            settings.response.model = env_model

        env_cap = _get_env("DAILY_USD_CAP")
        if env_cap:
            cap = float(env_cap)
            if cap < 0:
                raise ValueError("DAILY_USD_CAP não pode ser negativo.")
            settings.budget.daily_usd_cap = cap

        env_fallback = _get_env("BUDGET_FALLBACK_PROVIDER")
        if env_fallback:
            settings.response.fallback_provider = env_fallback

        settings.cloud.enabled = _parse_bool(_get_env("CLOUD_ENABLED"), settings.cloud.enabled)
        env_worker = _get_env("CLOUD_WORKER_URL")
        if env_worker:
            settings.cloud.worker_url = env_worker

        env_host = _get_env("BRIDGE_HOST")
        if env_host:
            settings.bridge.host = env_host

        env_obs = _get_env("OBSIDIAN_PERSONAS_DIR")
        if env_obs:
            settings.app.obsidian_personas_dir = env_obs

        env_port = _get_env("BRIDGE_PORT")
        if env_port:
            port = int(env_port)
            if not (1024 <= port <= 65535):
                raise ValueError("BRIDGE_PORT deve estar entre 1024 e 65535.")
            settings.bridge.port = port

    return settings
