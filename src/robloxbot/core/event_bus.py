"""Barramento assíncrono simples para desacoplar os motores do bot."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

EventHandler = Callable[[Any], Awaitable[None] | None]


@dataclass(frozen=True)
class EventEnvelope:
    """Registro de um evento publicado no barramento."""

    topic: str
    payload: Any
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class DispatchReport:
    """Resultado determinístico da publicação de um evento."""

    topic: str
    delivered: int = 0
    errors: list[Exception] = field(default_factory=list)


class EventBus:
    """Pub/sub em memória com suporte a handlers síncronos e assíncronos.

    Erros em um assinante são isolados e reportados em ``DispatchReport.errors``
    para evitar que uma falha secundária (ex.: HUD/log) derrube o pipeline de voz.
    """

    def __init__(self, *, history_size: int = 100) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._history: deque[EventEnvelope] = deque(maxlen=max(0, history_size))

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        if not topic or not topic.strip():
            raise ValueError("Nome do tópico não pode ser vazio.")
        if handler not in self._subscribers[topic]:
            self._subscribers[topic].append(handler)

    def unsubscribe(self, topic: str, handler: EventHandler) -> bool:
        handlers = self._subscribers.get(topic)
        if not handlers or handler not in handlers:
            return False
        handlers.remove(handler)
        if not handlers:
            del self._subscribers[topic]
        return True

    def subscriber_count(self, topic: str | None = None) -> int:
        if topic is not None:
            return len(self._subscribers.get(topic, ()))
        return sum(len(items) for items in self._subscribers.values())

    @property
    def history(self) -> list[EventEnvelope]:
        return list(self._history)

    async def publish(self, topic: str, payload: Any) -> DispatchReport:
        if not topic or not topic.strip():
            raise ValueError("Nome do tópico não pode ser vazio.")

        self._history.append(EventEnvelope(topic=topic, payload=payload))
        report = DispatchReport(topic=topic)

        # Copia a lista para permitir unsubscribe durante o dispatch com segurança.
        for handler in list(self._subscribers.get(topic, ())):
            try:
                result = handler(payload)
                if inspect.isawaitable(result):
                    await result
                report.delivered += 1
            except Exception as exc:  # pragma: no cover - coberto por teste específico
                logger.exception("Falha ao processar evento '%s' em %r", topic, handler)
                report.errors.append(exc)

        return report

    def publish_sync(self, topic: str, payload: Any) -> DispatchReport:
        """Atalho síncrono útil em CLIs simples e callbacks tkinter."""
        return asyncio.run(self.publish(topic, payload))
