"""Fila thread-safe de pacotes NpcPacket para a ponte local FastAPI -> Roblox Studio."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Literal

from robloxbot.core.contracts import Mood, NpcPacket

MoveAction = Literal[
    "stop",
    "walk_front",
    "walk_back",
    "walk_left",
    "walk_right",
    "wander_on",
    "wander_off",
]

VALID_MOVE_ACTIONS: tuple[MoveAction, ...] = (
    "stop",
    "walk_front",
    "walk_back",
    "walk_left",
    "walk_right",
    "wander_on",
    "wander_off",
)


def estimate_speech_duration_sec(text: str) -> float:
    """Estima duração confortável do balão de fala (base ~14 chars/s em PT-BR)."""
    cleaned = text.strip()
    if not cleaned:
        return 0.0
    return round(max(2.5, min(12.0, len(cleaned) / 14.0 + 1.2)), 2)


class NpcBridgeState:
    """Mantém sequência monotônica, buffer circular e heartbeat do Roblox Studio."""

    def __init__(self, *, max_packets: int = 100, connected_window_sec: float = 3.0) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._packets: deque[NpcPacket] = deque(maxlen=max(10, max_packets))
        self._last_poll_mono: float | None = None
        self._poll_count = 0
        self._connected_window_sec = connected_window_sec

    @property
    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def enqueue_speech(
        self,
        text: str,
        *,
        emotion: Mood = "idle",
        duration_sec: float | None = None,
    ) -> NpcPacket:
        cleaned = text.strip()[:500]
        if not cleaned:
            raise ValueError("Texto de fala vazio.")
        dur = duration_sec if duration_sec is not None else estimate_speech_duration_sec(cleaned)
        with self._lock:
            self._seq += 1
            pkt = NpcPacket(
                seq=self._seq,
                speech_text=cleaned,
                emotion=emotion,
                gesture="none",
                duration_sec=round(max(0.0, min(60.0, dur)), 2),
            )
            self._packets.append(pkt)
            return pkt

    def enqueue_move(self, action: MoveAction) -> NpcPacket:
        if action not in VALID_MOVE_ACTIONS:
            raise ValueError(f"Ação de movimento inválida: {action}")
        with self._lock:
            self._seq += 1
            pkt = NpcPacket(
                seq=self._seq,
                speech_text="",
                emotion="idle",
                gesture=action,
                duration_sec=0.0,
            )
            self._packets.append(pkt)
            return pkt

    def next_since(self, since: int = 0) -> tuple[int, list[NpcPacket]]:
        """Retorna pacotes com seq > since e atualiza o heartbeat do Roblox Studio."""
        with self._lock:
            self._last_poll_mono = time.monotonic()
            self._poll_count += 1
            unseen = [p for p in self._packets if p.seq > since]
            return self._seq, unseen

    def clear(self) -> int:
        with self._lock:
            self._packets.clear()
            return self._seq

    def status(self) -> dict[str, object]:
        with self._lock:
            age = (
                round(time.monotonic() - self._last_poll_mono, 2)
                if self._last_poll_mono is not None
                else None
            )
            connected = age is not None and age <= self._connected_window_sec
            return {
                "latest_seq": self._seq,
                "queue_size": len(self._packets),
                "poll_count": self._poll_count,
                "last_poll_age_sec": age,
                "studio_connected": connected,
            }
