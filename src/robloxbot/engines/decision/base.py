"""Contratos, normalização PT-BR e catálogo de intenções do DecisionEngine (System 1)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal, Protocol

from robloxbot.core.contracts import DecisionResult, Mood, RouteTarget

QuickReplySource = Literal["rule_quick_reply", "response_cache"]

_NON_WORD_RE = re.compile(r"[^a-z0-9\s]+")
_MULTI_SPACE_RE = re.compile(r"\s+")

INTENT_SPECS: dict[str, tuple[Mood, str, RouteTarget]] = {
    "greeting": ("happy", "wave", "cache"),
    "farewell": ("idle", "wave", "cache"),
    "thanks": ("happy", "nod", "cache"),
    "compliment": ("happy", "cheer", "cache"),
    "status_check": ("curious", "head_tilt", "cache"),
    "identity_check": ("happy", "point_self", "cache"),
    "laughter": ("happy", "laugh", "cache"),
    "insult_tease": ("annoyed", "cross_arms", "cache"),
    "surprise_react": ("surprised", "jump_back", "llm"),
    "ignore_noise": ("idle", "none", "ignore"),
    "question_open": ("thinking", "chin_scratch", "llm"),
    "statement_chat": ("curious", "nod", "llm"),
}


def normalize_pt(text: str) -> str:
    """Normaliza texto PT-BR para matching determinístico e chave de cache."""
    raw = unicodedata.normalize("NFKD", text.strip().lower())
    ascii_only = raw.encode("ascii", "ignore").decode("ascii")
    cleaned = _NON_WORD_RE.sub(" ", ascii_only)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


@dataclass(frozen=True)
class QuickReplyHit:
    """Resposta rápida servida localmente em < 1 ms (sem rede nem LLM)."""

    text: str
    intent: str
    emotion: Mood
    gesture: str
    source: QuickReplySource
    latency_ms: float


class DecisionEngine(Protocol):
    """Interface plugável do motor de decisão rápida (System 1)."""

    engine_name: str
    device: str

    def classify(self, text: str, *, input_id: str = "in_local") -> DecisionResult: ...
