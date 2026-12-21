"""Testes offline do motor de resposta (memória curta, SentenceBuffer, SSE, fallback)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import BudgetSettings, load_settings
from robloxbot.engines.response.base import (
    ChatMessage,
    SentenceBuffer,
    ShortTermMemory,
    StreamEvent,
)
from robloxbot.engines.response.cli import build_parser
from robloxbot.engines.response.openai_compat_provider import (
    OpenAICompatLLMProvider,
    parse_sse_line,
)
from robloxbot.engines.response.router import ResponseEngine
from robloxbot.engines.response.stub_provider import LocalStubLLMProvider


class _FailingProvider:
    provider_name = "gemini"
    model_name = "gemini-3.1-flash-lite"

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        del messages, system_prompt
        raise RuntimeError("429 quota exceeded")


def test_short_term_memory_sliding_window() -> None:
    mem = ShortTermMemory(max_turns=2)
    mem.add("user", "u1")
    mem.add("assistant", "a1")
    mem.add("user", "u2")
    mem.add("assistant", "a2")
    mem.add("user", "u3")
    mem.add("assistant", "a3")
    msgs = mem.messages()
    assert len(msgs) == 4
    assert [m.content for m in msgs] == ["u2", "a2", "u3", "a3"]
    assert mem.turns == 2
    mem.clear()
    assert mem.messages() == []


def test_sentence_buffer_splits_streaming_text() -> None:
    buf = SentenceBuffer(min_chars=8)
    assert buf.push("Olá amigo") == []
    out1 = buf.push("! Tudo bem por aí? Vamos ")
    assert out1 == ["Olá amigo!", "Tudo bem por aí?"]
    assert buf.push("jogar agora.") == ["Vamos jogar agora."]
    assert buf.flush() is None

    buf_merge = SentenceBuffer(min_chars=12)
    assert buf_merge.push("Oi! Tudo bem por aí?") == ["Oi! Tudo bem por aí?"]

    buf2 = SentenceBuffer()
    assert buf2.push("Sem ponto final") == []
    assert buf2.flush() == "Sem ponto final"


def test_parse_sse_line_extracts_openai_delta() -> None:
    line = 'data: {"choices":[{"delta":{"content":"Oi!"}}]}'
    assert parse_sse_line(line) == ("Oi!", False)
    assert parse_sse_line("data: [DONE]") == ("", True)
    assert parse_sse_line(": keepalive") == ("", False)
    assert parse_sse_line("data: {invalid") == ("", False)


def test_colab_provider_requires_enabled_and_url() -> None:
    off = OpenAICompatLLMProvider("https://x.trycloudflare.com", enabled=False)
    with pytest.raises(RuntimeError, match="CLOUD_ENABLED=false"):
        list(off.stream([ChatMessage(role="user", content="oi")], system_prompt="sys"))

    empty = OpenAICompatLLMProvider("", enabled=True)
    with pytest.raises(RuntimeError, match="CLOUD_WORKER_URL"):
        list(empty.stream([ChatMessage(role="user", content="oi")], system_prompt="sys"))


def test_response_engine_fallback_and_logging(tmp_path: Path) -> None:
    settings = load_settings(apply_env_overrides=False)
    guard = BudgetGuard(BudgetSettings(daily_usd_cap=0.0), log_path=tmp_path / "usage.jsonl")
    engine = ResponseEngine(
        settings,
        provider=_FailingProvider(),
        fallback_provider=LocalStubLLMProvider(),
        budget_guard=guard,
        enable_fast_path=False,
    )
    deltas: list[str] = []
    sentences: list[str] = []
    res = engine.respond_stream(
        "Oi, tudo bem?",
        on_delta=deltas.append,
        on_sentence=sentences.append,
    )
    assert res.used_fallback is True
    assert res.provider == "local_stub"
    assert "429" in res.fallback_reason
    assert "".join(deltas).strip() == res.text
    assert len(sentences) >= 1
    assert engine.memory.turns == 1
    snap = guard.snapshot()
    assert snap.requests_allowed == 1
    assert snap.spent_usd == 0.0


def test_response_engine_blocks_when_token_limit_hit(tmp_path: Path) -> None:
    settings = load_settings(apply_env_overrides=False)
    guard = BudgetGuard(
        BudgetSettings(daily_usd_cap=0.0, daily_token_limit=50),
        log_path=tmp_path / "usage.jsonl",
    )
    engine = ResponseEngine(
        settings,
        provider=_FailingProvider(),
        fallback_provider=LocalStubLLMProvider(),
        budget_guard=guard,
        enable_fast_path=False,
    )
    res = engine.respond_stream("Olá!")
    assert res.used_fallback is True
    assert "tokens" in res.fallback_reason.lower()


def test_chat_cli_parser() -> None:
    args = build_parser().parse_args(["Oi", "--provider", "colab", "--stream-tts", "--json"])
    assert args.provider == "colab"
    assert args.stream_tts is True
    assert args.json is True
