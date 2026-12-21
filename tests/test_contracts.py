"""Testes dos contratos tipados Pydantic."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from robloxbot.core.contracts import (
    BotReply,
    DecisionResult,
    NpcPacket,
    ReactionState,
    VoiceInput,
)


def test_voice_input_valid_and_defaults() -> None:
    vi = VoiceInput(source="mic", text="Oi bot!")
    assert vi.id.startswith("in_")
    assert vi.language == "pt-BR"
    assert vi.stt_latency_ms == 0.0
    assert vi.timestamp.tzinfo is not None


def test_voice_input_rejects_empty_text_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        VoiceInput(source="text", text="")
    with pytest.raises(ValidationError):
        VoiceInput(source="text", text="ok", extra_field="nope")  # type: ignore[call-arg]


def test_decision_result_bounds() -> None:
    dr = DecisionResult(
        input_id="in_1",
        engine="rule",
        intent="greeting",
        emotion="happy",
        gesture="wave",
        route="cache",
        confidence=0.92,
        latency_ms=0.4,
    )
    assert dr.route == "cache"
    with pytest.raises(ValidationError):
        DecisionResult(
            input_id="in_1",
            engine="rule",
            intent="greeting",
            confidence=1.5,
        )


def test_reaction_state_and_npc_packet_roundtrip() -> None:
    rs = ReactionState(mood="curious", intensity=0.6)
    assert rs.mood == "curious"
    pkt = NpcPacket(
        seq=1,
        speech_text="Tudo bem?",
        emotion="happy",
        gesture="wave",
        duration_sec=2.1,
    )
    reloaded = NpcPacket.model_validate_json(pkt.model_dump_json())
    assert reloaded == pkt


def test_bot_reply_rejects_negative_cost() -> None:
    with pytest.raises(ValidationError):
        BotReply(
            input_id="in_1",
            text="Oi",
            provider="gemini",
            model="gemini-3.1-flash-lite",
            estimated_usd=-0.01,
        )
