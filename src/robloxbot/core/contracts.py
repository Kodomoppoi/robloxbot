"""Contratos tipados (Pydantic) trafegados entre todos os motores via EventBus."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

InputSource = Literal["mic", "text"]
Mood = Literal["idle", "curious", "happy", "surprised", "annoyed", "thinking"]
RouteTarget = Literal["cache", "llm", "ignore"]


def utc_now() -> datetime:
    """Retorna timestamp timezone-aware em UTC."""
    return datetime.now(UTC)


def new_id(prefix: str = "evt") -> str:
    """Gera identificador curto único para rastreio de eventos."""
    return f"{prefix}_{uuid4().hex[:12]}"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class VoiceInput(_StrictModel):
    """Entrada normalizada vinda do Push-to-Talk (STT) ou caixa de texto."""

    id: str = Field(default_factory=lambda: new_id("in"))
    timestamp: datetime = Field(default_factory=utc_now)
    source: InputSource
    text: str = Field(min_length=1, max_length=2000)
    language: str = "pt-BR"
    stt_latency_ms: float = Field(default=0.0, ge=0.0)


class DecisionResult(_StrictModel):
    """Saída estruturada do DecisionEngine (System 1, em CPU)."""

    input_id: str = Field(min_length=1)
    engine: str = Field(min_length=1)
    intent: str = Field(min_length=1)
    emotion: Mood = "idle"
    gesture: str = "none"
    route: RouteTarget = "llm"
    confidence: float = Field(ge=0.0, le=1.0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class ReactionState(_StrictModel):
    """Estado emocional atual mantido pelo motor de reações."""

    mood: Mood = "idle"
    intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    cooldown_until: datetime | None = None
    changed_at: datetime = Field(default_factory=utc_now)


class BotReply(_StrictModel):
    """Resposta final do motor de resposta (System 2) + métricas de voz e custo."""

    input_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=2000)
    emotion: Mood = "idle"
    gesture: str = "none"
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    llm_latency_ms: float = Field(default=0.0, ge=0.0)
    tts_latency_ms: float = Field(default=0.0, ge=0.0)
    estimated_usd: float = Field(default=0.0, ge=0.0)


class NpcPacket(_StrictModel):
    """Pacote enviado pela ponte FastAPI ao NPC R15 no Roblox Studio (Luau)."""

    seq: int = Field(ge=0)
    speech_text: str = Field(default="", max_length=500)
    emotion: Mood = "idle"
    gesture: str = "none"
    duration_sec: float = Field(default=0.0, ge=0.0, le=60.0)
    timestamp: datetime = Field(default_factory=utc_now)


class UsageRecord(_StrictModel):
    """Registro append-only gravado em logs/usage.jsonl pelo BudgetGuard."""

    timestamp: datetime = Field(default_factory=utc_now)
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    estimated_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    blocked: bool = False
    reason: str = ""
