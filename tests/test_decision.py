"""Testes offline do motor de decisão rápida (System 1), cache e benchmark PT-BR."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import BudgetSettings, load_settings
from robloxbot.core.contracts import DecisionResult
from robloxbot.engines.decision.adapters import (
    GeminiDecisionAdapter,
    GlinerDecisionAdapter,
    LayaDecisionAdapter,
    build_decision_engine,
)
from robloxbot.engines.decision.base import normalize_pt
from robloxbot.engines.decision.benchmark import (
    PTBR_DECISION_DATASET,
    run_decision_benchmark,
    simulate_fast_path_savings,
)
from robloxbot.engines.decision.cache import QuickReplyCache
from robloxbot.engines.decision.cli import build_parser
from robloxbot.engines.decision.rule_engine import RuleEngine, is_cacheable_dynamic_query
from robloxbot.engines.response.base import ChatMessage, StreamEvent
from robloxbot.engines.response.router import ResponseEngine


class _CountingLLMProvider:
    provider_name = "colab"
    model_name = "llama3.2:3b"

    def __init__(self, reply: str = "Lua é uma linguagem leve e ótima pro Roblox.") -> None:
        self.calls = 0
        self._reply = reply

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        del messages, system_prompt
        self.calls += 1
        yield StreamEvent(delta_text=self._reply)
        yield StreamEvent(done=True, tokens_in=12, tokens_out=10)


def test_normalize_pt_strips_accents_and_punctuation() -> None:
    assert normalize_pt("  Olá,   tudo  BÉM?! ") == "ola tudo bem"
    assert normalize_pt("Até já!!!") == "ate ja"


def test_rule_engine_routes_pure_vs_traps_correctly() -> None:
    eng = RuleEngine()

    g = eng.classify("Oi, tudo bem?")
    assert g.intent == "greeting"
    assert g.route == "cache"
    assert g.emotion == "happy"

    trap = eng.classify("Oi, me explica como funciona um script em Luau?")
    assert trap.intent == "question_open"
    assert trap.route == "llm"
    assert trap.emotion == "thinking"

    trap2 = eng.classify("Valeu, mas como eu pulo mais alto no obby?")
    assert trap2.route == "llm"

    noise = eng.classify("hmm")
    assert noise.intent == "ignore_noise"
    assert noise.route == "ignore"

    surprise = eng.classify("Nossa, explodiu tudo!")
    assert surprise.intent == "surprise_react"
    assert surprise.emotion == "surprised"
    assert surprise.route == "llm"


def test_quick_reply_cache_rotates_and_remembers_dynamic(tmp_path: Path) -> None:
    persona = tmp_path / "persona.yaml"
    persona.write_text(
        'name: "Caderno"\nquick_replies:\n  greeting:\n    - "Oi um"\n    - "Oi dois"\n',
        encoding="utf-8",
    )
    cache = QuickReplyCache(persona_path=persona, max_entries=2)
    eng = RuleEngine()
    dec = eng.classify("Oi!")

    h1 = cache.lookup_quick_reply(dec)
    h2 = cache.lookup_quick_reply(dec)
    assert h1 is not None and h2 is not None
    assert h1.text == "Oi um"
    assert h2.text == "Oi dois"

    assert is_cacheable_dynamic_query("Qual a capital do Brasil?") is True
    assert is_cacheable_dynamic_query("Que horas são agora?") is False

    q_dec = eng.classify("Qual a capital do Brasil?")
    assert cache.remember("Qual a capital do Brasil?", "Brasília!", q_dec) is True
    assert cache.remember("O que fazer agora?", "Espera.", q_dec) is False

    dyn = cache.lookup_dynamic("qual a capital do brasil")
    assert dyn is not None
    assert dyn.source == "response_cache"
    assert dyn.text == "Brasília!"


def test_response_engine_fast_path_bypasses_llm_and_fires_emotion(tmp_path: Path) -> None:
    settings = load_settings(apply_env_overrides=False)
    guard = BudgetGuard(BudgetSettings(daily_usd_cap=0.0), log_path=tmp_path / "usage.jsonl")
    llm = _CountingLLMProvider("Eu gosto muito de obby!")
    engine = ResponseEngine(
        settings,
        provider=llm,
        budget_guard=guard,
        enable_fast_path=True,
    )
    seen_decisions: list[DecisionResult] = []

    # 1. Saudação -> cache local, zero chamadas ao LLM!
    r1 = engine.respond_stream("Oi!", on_decision=seen_decisions.append)
    assert r1.route == "cache"
    assert r1.cache_hit is True
    assert r1.provider == "local_cache"
    assert llm.calls == 0
    assert seen_decisions[-1].emotion == "happy"

    # 2. Ruído -> ignorado sem gastar rede.
    r2 = engine.respond_stream("...", on_decision=seen_decisions.append)
    assert r2.route == "ignore"
    assert r2.text == ""
    assert llm.calls == 0

    # 3. Pergunta aberta -> chama LLM uma única vez e guarda no cache dinâmico.
    r3 = engine.respond_stream(
        "Qual o seu jogo favorito no Roblox?",
        on_decision=seen_decisions.append,
    )
    assert r3.route == "llm"
    assert r3.cache_hit is False
    assert llm.calls == 1

    # 4. Mesma pergunta repetida -> acerta cache dinâmico (0 chamadas extras!).
    r4 = engine.respond_stream("qual o seu jogo favorito no roblox")
    assert r4.route == "cache"
    assert r4.cache_hit is True
    assert r4.text == "Eu gosto muito de obby!"
    assert llm.calls == 1


def test_optional_adapters_fail_gracefully_without_downloads(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="laya"):
        LayaDecisionAdapter().classify("oi")
    with pytest.raises(RuntimeError, match="gliner"):
        GlinerDecisionAdapter().classify("oi")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiDecisionAdapter().classify("oi")
    assert build_decision_engine("rule").engine_name == "rule"


def test_ptbr_benchmark_and_fast_path_savings() -> None:
    bench = run_decision_benchmark(iterations=2)
    assert bench["samples"] == len(PTBR_DECISION_DATASET)
    assert bench["route_accuracy_pct"] >= 95.0
    assert bench["trap_route_accuracy_pct"] == 100.0
    assert bench["p50_ms"] < 1.0

    savings = simulate_fast_path_savings(
        llm_ttft_ms=308.85,
        llm_total_ms=789.64,
        stt_ms=191.39,
        tts_ttfa_ms=46.8,
    )
    assert savings["llm_calls_after"] < savings["llm_calls_before"]
    assert savings["dynamic_cache_hits"] == 1
    assert savings["speedup_x"] > 1.5


def test_decision_cli_parser() -> None:
    args = build_parser().parse_args(["Oi!", "--engine", "rule", "--json"])
    assert args.engine == "rule"
    assert args.json is True
