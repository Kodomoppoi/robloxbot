"""Testes do barramento assíncrono EventBus."""

from __future__ import annotations

import asyncio

import pytest

from robloxbot.core.event_bus import EventBus


def test_sync_and_async_handlers_receive_event() -> None:
    bus = EventBus(history_size=5)
    seen: list[str] = []

    def sync_handler(msg: str) -> None:
        seen.append(f"sync:{msg}")

    async def async_handler(msg: str) -> None:
        await asyncio.sleep(0)
        seen.append(f"async:{msg}")

    bus.subscribe("chat", sync_handler)
    bus.subscribe("chat", async_handler)
    bus.subscribe("chat", sync_handler)  # duplicata ignorada

    assert bus.subscriber_count("chat") == 2
    report = bus.publish_sync("chat", "ola")
    assert report.delivered == 2
    assert report.errors == []
    assert seen == ["sync:ola", "async:ola"]
    assert len(bus.history) == 1


def test_error_in_one_handler_does_not_block_others() -> None:
    bus = EventBus()
    ok_calls: list[int] = []

    def broken(_: int) -> None:
        raise RuntimeError("boom")

    def healthy(val: int) -> None:
        ok_calls.append(val)

    bus.subscribe("tick", broken)
    bus.subscribe("tick", healthy)

    report = bus.publish_sync("tick", 42)
    assert report.delivered == 1
    assert len(report.errors) == 1
    assert ok_calls == [42]


def test_unsubscribe_and_empty_topic_validation() -> None:
    bus = EventBus()

    def handler(_: object) -> None:
        pass

    bus.subscribe("x", handler)
    assert bus.unsubscribe("x", handler) is True
    assert bus.unsubscribe("x", handler) is False
    assert bus.subscriber_count() == 0

    with pytest.raises(ValueError):
        bus.subscribe("", handler)
    with pytest.raises(ValueError):
        bus.publish_sync("  ", None)
