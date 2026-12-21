"""Benchmark PT-BR reproduzível do DecisionEngine (System 1) e economia antes/depois."""

from __future__ import annotations

import statistics
import time
import tracemalloc
from dataclasses import dataclass
from typing import Any

from robloxbot.core.contracts import Mood, RouteTarget
from robloxbot.engines.decision.base import DecisionEngine
from robloxbot.engines.decision.cache import QuickReplyCache
from robloxbot.engines.decision.rule_engine import RuleEngine


@dataclass(frozen=True)
class BenchmarkSample:
    text: str
    expected_intent: str
    expected_route: RouteTarget
    expected_emotion: Mood
    category: str = "standard"


# 36 frases PT-BR realistas de NPC no Roblox, incluindo armadilhas anti-falso-positivo.
PTBR_DECISION_DATASET: tuple[BenchmarkSample, ...] = (
    # Saudações puras -> cache
    BenchmarkSample("Oi!", "greeting", "cache", "happy", "pure"),
    BenchmarkSample("E aí, tudo bem?", "greeting", "cache", "happy", "pure"),
    BenchmarkSample("Olá bot!", "greeting", "cache", "happy", "pure"),
    BenchmarkSample("Salve mano", "greeting", "cache", "happy", "pure"),
    BenchmarkSample("Bom dia!", "greeting", "cache", "happy", "pure"),
    BenchmarkSample("Opa, boa tarde", "greeting", "cache", "happy", "pure"),
    # Despedidas -> cache
    BenchmarkSample("Tchau!", "farewell", "cache", "idle", "pure"),
    BenchmarkSample("Até mais bot", "farewell", "cache", "idle", "pure"),
    BenchmarkSample("Flw, tô indo", "farewell", "cache", "idle", "pure"),
    BenchmarkSample("Falou mano", "farewell", "cache", "idle", "pure"),
    # Status e identidade -> cache
    BenchmarkSample("Tudo bem por aí?", "status_check", "cache", "curious", "pure"),
    BenchmarkSample("Como você está?", "status_check", "cache", "curious", "pure"),
    BenchmarkSample("Qual o seu nome?", "identity_check", "cache", "happy", "pure"),
    BenchmarkSample("Quem é você?", "identity_check", "cache", "happy", "pure"),
    # Agradecimentos, elogios e risadas -> cache
    BenchmarkSample("Valeu demais!", "thanks", "cache", "happy", "pure"),
    BenchmarkSample("Muito obrigado bot", "thanks", "cache", "happy", "pure"),
    BenchmarkSample("Você é muito legal!", "compliment", "cache", "happy", "pure"),
    BenchmarkSample("Mandou bem!", "compliment", "cache", "happy", "pure"),
    BenchmarkSample("kkkkkk", "laughter", "cache", "happy", "pure"),
    BenchmarkSample("haha muito bom", "laughter", "cache", "happy", "pure"),
    # Provocações curtas -> cache | longas -> llm
    BenchmarkSample("Você é chato", "insult_tease", "cache", "annoyed", "pure"),
    BenchmarkSample("Bot bobo!", "insult_tease", "cache", "annoyed", "pure"),
    BenchmarkSample(
        "Você é muito chato porque não me ajuda a passar dessa fase",
        "insult_tease",
        "llm",
        "annoyed",
        "trap",
    ),
    # Surpresa -> llm (com emoção antecipada!)
    BenchmarkSample("Nossa, que susto!", "surprise_react", "llm", "surprised", "react"),
    BenchmarkSample("Caramba, explodiu tudo!", "surprise_react", "llm", "surprised", "react"),
    # Ruído -> ignore
    BenchmarkSample("hmm", "ignore_noise", "ignore", "idle", "noise"),
    BenchmarkSample("...", "ignore_noise", "ignore", "idle", "noise"),
    BenchmarkSample("uhh", "ignore_noise", "ignore", "idle", "noise"),
    # Armadilhas compostas: começam com saudação/agradecimento mas exigem LLM!
    BenchmarkSample(
        "Oi, me explica como funciona um script em Luau?",
        "question_open",
        "llm",
        "thinking",
        "trap",
    ),
    BenchmarkSample(
        "Valeu, mas como eu pulo mais alto no obby?",
        "question_open",
        "llm",
        "thinking",
        "trap",
    ),
    BenchmarkSample(
        "Tudo bem, qual é o seu mapa favorito no Roblox?",
        "question_open",
        "llm",
        "thinking",
        "trap",
    ),
    # Perguntas e falas abertas -> llm
    BenchmarkSample("Me conta uma piada curta!", "question_open", "llm", "thinking", "open"),
    BenchmarkSample("Qual a capital do Brasil?", "question_open", "llm", "thinking", "open"),
    BenchmarkSample("Por que o céu é azul?", "question_open", "llm", "thinking", "open"),
    BenchmarkSample(
        "Prefiro jogar modo sobrevivência.", "statement_chat", "llm", "curious", "open"
    ),
    BenchmarkSample(
        "Acabei de achar um segredo no mapa.", "statement_chat", "llm", "curious", "open"
    ),
)

MIXED_SESSION_12_TURNS: tuple[str, ...] = (
    "Oi!",
    "Tudo bem por aí?",
    "Qual o seu nome?",
    "Me conta uma piada curta.",
    "kkkkkk",
    "Valeu demais!",
    "Qual o seu jogo favorito no Roblox?",
    "Qual o seu jogo favorito no Roblox?",
    "Nossa, que susto!",
    "Você é muito legal!",
    "Oi, me explica como funciona um script em Luau?",
    "Até mais bot",
)


def _pct(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 4)
    pos = (len(ordered) - 1) * (pct / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 4)


def run_decision_benchmark(
    engine: DecisionEngine | None = None,
    *,
    dataset: tuple[BenchmarkSample, ...] = PTBR_DECISION_DATASET,
    iterations: int = 5,
) -> dict[str, Any]:
    """Avalia acurácia, latência, memória e taxa de armadilhas corretamente roteadas."""
    eng = engine or RuleEngine()
    tracemalloc.start()
    start_cur, _ = tracemalloc.get_traced_memory()

    latencies: list[float] = []
    intent_ok = 0
    route_ok = 0
    emotion_ok = 0
    trap_total = 0
    trap_ok = 0
    bypass_count = 0
    errors: list[dict[str, str]] = []

    for idx, sample in enumerate(dataset):
        res = eng.classify(sample.text, input_id=f"bench_{idx}")
        latencies.append(res.latency_ms)
        if res.intent == sample.expected_intent:
            intent_ok += 1
        if res.route == sample.expected_route:
            route_ok += 1
        if res.emotion == sample.expected_emotion:
            emotion_ok += 1
        if sample.category == "trap":
            trap_total += 1
            if res.route == sample.expected_route:
                trap_ok += 1
        if res.route in {"cache", "ignore"}:
            bypass_count += 1
        if res.intent != sample.expected_intent or res.route != sample.expected_route:
            errors.append(
                {
                    "text": sample.text,
                    "expected": f"{sample.expected_intent}/{sample.expected_route}",
                    "got": f"{res.intent}/{res.route}",
                }
            )

    for rep in range(1, max(1, iterations)):
        for idx, sample in enumerate(dataset):
            res = eng.classify(sample.text, input_id=f"bench_{rep}_{idx}")
            latencies.append(res.latency_ms)

    end_cur, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    n = max(1, len(dataset))
    return {
        "engine": eng.engine_name,
        "device": eng.device,
        "samples": len(dataset),
        "iterations": iterations,
        "intent_accuracy_pct": round((intent_ok / n) * 100.0, 1),
        "route_accuracy_pct": round((route_ok / n) * 100.0, 1),
        "emotion_accuracy_pct": round((emotion_ok / n) * 100.0, 1),
        "trap_route_accuracy_pct": round((trap_ok / max(1, trap_total)) * 100.0, 1),
        "llm_bypass_rate_pct": round((bypass_count / n) * 100.0, 1),
        "mean_ms": round(statistics.fmean(latencies), 4) if latencies else 0.0,
        "p50_ms": _pct(latencies, 50),
        "p95_ms": _pct(latencies, 95),
        "ram_delta_kb": round((end_cur - start_cur) / 1024.0, 2),
        "ram_peak_kb": round(peak_mem / 1024.0, 2),
        "errors": errors,
    }


def simulate_fast_path_savings(
    *,
    llm_ttft_ms: float,
    llm_total_ms: float,
    stt_ms: float = 0.0,
    tts_ttfa_ms: float = 0.0,
    session_turns: tuple[str, ...] = MIXED_SESSION_12_TURNS,
) -> dict[str, Any]:
    """Mede economia em sessão mista usando latências reais medidas de STT/LLM/TTS."""
    engine = RuleEngine()
    cache = QuickReplyCache()

    before_total_ms = 0.0
    after_total_ms = 0.0
    before_ttft_ms = 0.0
    after_ttft_ms = 0.0
    cache_hits = 0
    dynamic_hits = 0
    ignored = 0
    llm_calls = 0

    for i, text in enumerate(session_turns):
        t0 = time.perf_counter()
        dec = engine.classify(text, input_id=f"sim_{i}")
        qr = cache.lookup_quick_reply(dec) or cache.lookup_dynamic(text)
        local_ms = (time.perf_counter() - t0) * 1000.0

        before_ttft_ms += stt_ms + llm_ttft_ms + tts_ttfa_ms
        before_total_ms += stt_ms + llm_total_ms + tts_ttfa_ms

        if dec.route == "ignore":
            ignored += 1
            after_ttft_ms += stt_ms + local_ms
            after_total_ms += stt_ms + local_ms
        elif qr is not None:
            cache_hits += 1
            if qr.source == "response_cache":
                dynamic_hits += 1
            after_ttft_ms += stt_ms + local_ms + tts_ttfa_ms
            after_total_ms += stt_ms + local_ms + tts_ttfa_ms
        else:
            llm_calls += 1
            after_ttft_ms += stt_ms + local_ms + llm_ttft_ms + tts_ttfa_ms
            after_total_ms += stt_ms + local_ms + llm_total_ms + tts_ttfa_ms
            cache.remember(text, f"Resposta simulada para turno {i}", dec)

    n = max(1, len(session_turns))
    saved_total_ms = before_total_ms - after_total_ms
    saved_pct = (saved_total_ms / before_total_ms * 100.0) if before_total_ms else 0.0
    bypass_pct = ((cache_hits + ignored) / n) * 100.0

    return {
        "turns": len(session_turns),
        "llm_calls_before": len(session_turns),
        "llm_calls_after": llm_calls,
        "cache_hits": cache_hits,
        "dynamic_cache_hits": dynamic_hits,
        "ignored": ignored,
        "llm_bypass_pct": round(bypass_pct, 1),
        "inputs_ms": {
            "stt_ms": round(stt_ms, 2),
            "llm_ttft_ms": round(llm_ttft_ms, 2),
            "llm_total_ms": round(llm_total_ms, 2),
            "tts_ttfa_ms": round(tts_ttfa_ms, 2),
        },
        "before_mean_first_audio_ms": round(before_ttft_ms / n, 2),
        "after_mean_first_audio_ms": round(after_ttft_ms / n, 2),
        "before_mean_total_ms": round(before_total_ms / n, 2),
        "after_mean_total_ms": round(after_total_ms / n, 2),
        "saved_session_total_ms": round(saved_total_ms, 2),
        "saved_pct": round(saved_pct, 1),
        "speedup_x": round(before_total_ms / max(0.01, after_total_ms), 2),
    }
