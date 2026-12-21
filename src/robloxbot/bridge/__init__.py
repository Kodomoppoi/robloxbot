"""Ponte local FastAPI (127.0.0.1:8787) entre Python e Roblox Studio (HttpService)."""

from robloxbot.bridge.server import BackgroundBridgeServer, create_app
from robloxbot.bridge.state import (
    VALID_MOVE_ACTIONS,
    MoveAction,
    NpcBridgeState,
    estimate_speech_duration_sec,
)

__all__ = [
    "VALID_MOVE_ACTIONS",
    "BackgroundBridgeServer",
    "MoveAction",
    "NpcBridgeState",
    "create_app",
    "estimate_speech_duration_sec",
]
