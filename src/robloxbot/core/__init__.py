"""Núcleo compartilhado: contratos, configuração, EventBus, BudgetGuard e diagnóstico."""

from robloxbot.core.budget_guard import (
    BudgetDecision,
    BudgetExceededError,
    BudgetGuard,
    BudgetSnapshot,
)
from robloxbot.core.config import AppSettings, load_settings
from robloxbot.core.contracts import (
    BotReply,
    DecisionResult,
    InputSource,
    Mood,
    NpcPacket,
    ReactionState,
    RouteTarget,
    UsageRecord,
    VoiceInput,
)
from robloxbot.core.event_bus import EventBus

__all__ = [
    "AppSettings",
    "BotReply",
    "BudgetDecision",
    "BudgetExceededError",
    "BudgetGuard",
    "BudgetSnapshot",
    "DecisionResult",
    "EventBus",
    "InputSource",
    "Mood",
    "NpcPacket",
    "ReactionState",
    "RouteTarget",
    "UsageRecord",
    "VoiceInput",
    "load_settings",
]
