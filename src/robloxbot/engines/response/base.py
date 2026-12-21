"""Contratos, memória curta e recorte de frases para streaming LLM -> TTS."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

from robloxbot.core.contracts import DecisionResult, ReactionState

Role = Literal["user", "assistant"]

_SENTENCE_END_RE = re.compile(r"([.!?…]+)(\s+|$)")


@dataclass(frozen=True)
class ChatMessage:
    """Turno individual da janela de memória curta."""

    role: Role
    content: str


@dataclass(frozen=True)
class StreamEvent:
    """Chunk incremental retornado por um LLMProvider em streaming."""

    delta_text: str = ""
    done: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    provider: str = ""
    model: str = ""


@dataclass(frozen=True)
class ResponseResult:
    """Resumo consolidado após concluir uma resposta (streaming ou completa)."""

    text: str
    provider: str
    model: str
    ttft_ms: float
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0
    estimated_usd: float = 0.0
    used_fallback: bool = False
    fallback_reason: str = ""
    sentences: list[str] = field(default_factory=list)
    decision: DecisionResult | None = None
    route: str = "llm"
    cache_hit: bool = False
    decision_ms: float = 0.0
    persona_id: str = ""
    reaction_state: ReactionState | None = None
    guardrail_violations: list[str] = field(default_factory=list)


class LLMProvider(Protocol):
    """Interface plugável de geração de resposta em streaming."""

    provider_name: str
    model_name: str

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]: ...


class ShortTermMemory:
    """Memória curta em janela deslizante de turnos (user + assistant)."""

    def __init__(self, max_turns: int = 8) -> None:
        self.max_turns = max(0, max_turns)
        self._messages: deque[ChatMessage] = deque(maxlen=self.max_turns * 2 or None)

    def add(self, role: Role, content: str) -> None:
        cleaned = content.strip()
        if not cleaned or self.max_turns == 0:
            return
        self._messages.append(ChatMessage(role=role, content=cleaned))

    def messages(self) -> list[ChatMessage]:
        return list(self._messages)

    def clear(self) -> None:
        self._messages.clear()

    @property
    def turns(self) -> int:
        return sum(1 for m in self._messages if m.role == "user")


class SentenceBuffer:
    """Acumula deltas de texto e libera frases completas para o Piper TTS tocar cedo."""

    def __init__(self, *, min_chars: int = 12) -> None:
        self.min_chars = max(1, min_chars)
        self._buf = ""

    def push(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        ready: list[str] = []

        while True:
            match = _SENTENCE_END_RE.search(self._buf)
            if not match:
                break
            end = match.end(1)
            candidate = self._buf[:end].strip()
            if len(candidate) < self.min_chars:
                # Evita quebrar em abreviações ou "Oi!" isolado curto demais antes de outra frase.
                next_match = _SENTENCE_END_RE.search(self._buf, pos=match.end())
                if not next_match:
                    break
                end = next_match.end(1)
                candidate = self._buf[:end].strip()
            if candidate:
                ready.append(candidate)
            self._buf = self._buf[end:].lstrip()

        return ready

    def flush(self) -> str | None:
        remainder = self._buf.strip()
        self._buf = ""
        return remainder or None


def build_prompt_transcript(messages: list[ChatMessage]) -> str:
    """Formata histórico em texto enxuto para provedores sem lista de turnos nativa."""
    lines: list[str] = []
    for msg in messages:
        prefix = "Jogador" if msg.role == "user" else "Bot"
        lines.append(f"{prefix}: {msg.content}")
    return "\n".join(lines)
