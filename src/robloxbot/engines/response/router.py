"""Orquestrador do motor de resposta (memória curta + BudgetGuard + streaming + fallback)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import AppSettings, resolve_project_root
from robloxbot.core.contracts import DecisionResult, new_id
from robloxbot.engines.behavior.persona import (
    PersonaProfile,
    compile_system_prompt,
    load_persona,
    sanitize_stream_chunk,
    validate_and_sanitize_reply,
)
from robloxbot.engines.behavior.reaction_engine import ReactionEngine
from robloxbot.engines.decision.adapters import build_decision_engine
from robloxbot.engines.decision.base import DecisionEngine
from robloxbot.engines.decision.cache import QuickReplyCache
from robloxbot.engines.decision.rule_engine import RuleEngine
from robloxbot.engines.response.base import (
    LLMProvider,
    ResponseResult,
    SentenceBuffer,
    ShortTermMemory,
)
from robloxbot.engines.response.gemini_provider import GeminiLLMProvider
from robloxbot.engines.response.openai_compat_provider import OpenAICompatLLMProvider
from robloxbot.engines.response.stub_provider import LocalStubLLMProvider

logger = logging.getLogger(__name__)


def load_system_prompt(persona_path: Path | None = None) -> str:
    """Constrói system prompt consistente a partir de .yaml ou Obsidian .md."""
    root = resolve_project_root()
    target = persona_path or (root / "config" / "personas" / "default.yaml")
    persona = load_persona(target)
    return compile_system_prompt(persona)


def build_provider(name: str, settings: AppSettings) -> LLMProvider:
    """Instancia o provedor pelo nome lógico ('gemini', 'colab' ou 'local_stub')."""
    key = name.strip().lower()
    if key == "gemini":
        return GeminiLLMProvider(model_name=settings.response.model)
    if key in {"colab", "ollama", "remote"}:
        return OpenAICompatLLMProvider(
            base_url=settings.cloud.worker_url,
            model_name="llama3.2:3b",
            timeout_sec=settings.cloud.timeout_sec,
            enabled=settings.cloud.enabled,
        )
    if key in {"local_stub", "stub"}:
        return LocalStubLLMProvider()
    raise ValueError(f"Provedor de resposta desconhecido: {name}")


class ResponseEngine:
    """Gerencia turnos, streaming frase-a-frase, BudgetGuard e fallback seguro."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        provider: LLMProvider | None = None,
        fallback_provider: LLMProvider | None = None,
        budget_guard: BudgetGuard | None = None,
        system_prompt: str | None = None,
        persona: PersonaProfile | None = None,
        reaction_engine: ReactionEngine | None = None,
        decision_engine: DecisionEngine | None = None,
        quick_reply_cache: QuickReplyCache | None = None,
        enable_fast_path: bool | None = None,
    ) -> None:
        self.settings = settings
        root = resolve_project_root()
        self.persona_path: Path | None = root / settings.app.persona_file
        self.persona: PersonaProfile = persona or load_persona(self.persona_path)
        self.reaction_engine: ReactionEngine = reaction_engine or ReactionEngine(self.persona)
        self.provider: LLMProvider = provider or build_provider(
            settings.response.provider, settings
        )
        self._apply_persona_to_provider()
        self.fallback_provider: LLMProvider = fallback_provider or LocalStubLLMProvider()
        self.budget_guard = budget_guard or BudgetGuard(
            settings.budget,
            fallback_provider=self.fallback_provider.provider_name,
            log_path=root / settings.budget.usage_log_file,
        )
        self.memory = ShortTermMemory(max_turns=settings.response.short_memory_turns)
        self._custom_system_prompt = system_prompt
        self.system_prompt = system_prompt or compile_system_prompt(self.persona)
        if decision_engine is not None:
            self.decision_engine: DecisionEngine = decision_engine
        else:
            try:
                self.decision_engine = build_decision_engine(settings.decision.provider, settings)
            except Exception:
                self.decision_engine = RuleEngine(
                    cache_confidence_threshold=settings.decision.cache_confidence_threshold
                )
        self.quick_reply_cache = quick_reply_cache or QuickReplyCache(
            persona=self.persona,
            max_entries=settings.decision.max_cache_entries,
        )
        self.enable_fast_path = (
            settings.decision.fast_path_enabled if enable_fast_path is None else enable_fast_path
        )

    def _apply_persona_to_provider(self) -> None:
        if hasattr(self.provider, "temperature"):
            self.provider.temperature = self.persona.temperature

    def set_provider(self, provider_name: str) -> None:
        self.provider = build_provider(provider_name, self.settings)
        self._apply_persona_to_provider()

    def set_persona(
        self,
        persona: PersonaProfile | Path,
        *,
        clear_memory: bool = True,
    ) -> PersonaProfile:
        """Troca a persona em tempo real sem vazamento de cache/memória."""
        if isinstance(persona, Path):
            self.persona_path = persona
            profile = load_persona(persona)
        else:
            profile = persona
        self.persona = profile
        self._custom_system_prompt = None
        self.system_prompt = compile_system_prompt(profile)
        self.reaction_engine.set_persona(profile)
        self.quick_reply_cache.set_persona(profile)
        self._apply_persona_to_provider()
        if clear_memory:
            self.memory.clear()
        return profile

    def respond_stream(
        self,
        user_text: str,
        *,
        on_delta: Callable[[str], None] | None = None,
        on_sentence: Callable[[str], None] | None = None,
        on_decision: Callable[[DecisionResult], None] | None = None,
    ) -> ResponseResult:
        cleaned = user_text.strip()
        if not cleaned:
            raise ValueError("Mensagem vazia não pode ser enviada ao motor de resposta.")

        # System 1 (CPU, < 1 ms): classifica antes de chamar qualquer rede/LLM.
        dec_res = self.decision_engine.classify(cleaned, input_id=new_id("in"))
        react_state = self.reaction_engine.update(dec_res)
        if on_decision:
            on_decision(dec_res)

        if self.enable_fast_path:
            if dec_res.route == "ignore" and dec_res.confidence >= 0.8:
                self.budget_guard.record_usage(
                    provider="local_decision",
                    model=f"{dec_res.engine}-ignore",
                    tokens_in=0,
                    tokens_out=0,
                    estimated_usd=0.0,
                    latency_ms=round(dec_res.latency_ms, 2),
                    blocked=False,
                    reason="fast_path:ignore",
                )
                return ResponseResult(
                    text="",
                    provider="local_decision",
                    model=f"{dec_res.engine}-ignore",
                    ttft_ms=round(dec_res.latency_ms, 2),
                    latency_ms=round(dec_res.latency_ms, 2),
                    decision=dec_res,
                    route="ignore",
                    cache_hit=False,
                    decision_ms=round(dec_res.latency_ms, 4),
                    persona_id=self.persona.id,
                    reaction_state=react_state,
                )

            hit = self.quick_reply_cache.lookup_quick_reply(
                dec_res
            ) or self.quick_reply_cache.lookup_dynamic(cleaned)
            if hit is not None:
                self.memory.add("user", cleaned)
                self.memory.add("assistant", hit.text)
                if on_delta:
                    on_delta(hit.text)
                if on_sentence:
                    on_sentence(hit.text)
                total_local_ms = round(dec_res.latency_ms + hit.latency_ms, 2)
                self.budget_guard.record_usage(
                    provider="local_cache",
                    model=hit.source,
                    tokens_in=0,
                    tokens_out=0,
                    estimated_usd=0.0,
                    latency_ms=total_local_ms,
                    blocked=False,
                    reason=f"fast_path:{hit.source}:{hit.intent}",
                )
                return ResponseResult(
                    text=hit.text,
                    provider="local_cache",
                    model=hit.source,
                    ttft_ms=total_local_ms,
                    latency_ms=total_local_ms,
                    sentences=[hit.text],
                    decision=dec_res,
                    route="cache",
                    cache_hit=True,
                    decision_ms=round(dec_res.latency_ms, 4),
                    persona_id=self.persona.id,
                    reaction_state=react_state,
                )

        active_prompt = self._custom_system_prompt or compile_system_prompt(
            self.persona,
            mood=react_state.mood,
            mood_hint=self.reaction_engine.hint_for_prompt(),
        )
        self.system_prompt = active_prompt
        self.memory.add("user", cleaned)
        messages = self.memory.messages()

        selected: LLMProvider = self.provider
        used_fallback = False
        fallback_reason = ""

        decision = self.budget_guard.check_allowed(
            selected.provider_name,
            estimated_usd=0.0,
            estimated_tokens=max(10, len(cleaned) // 4 + 80),
        )
        if not decision.allowed:
            selected = self.fallback_provider
            used_fallback = True
            fallback_reason = decision.reason

        t0 = time.perf_counter()
        ttft_ms: float | None = None
        chunks: list[str] = []
        sentences: list[str] = []
        tokens_in = 0
        tokens_out = 0
        sbuf = SentenceBuffer()

        def _consume(prov: LLMProvider) -> tuple[int, int]:
            nonlocal ttft_ms
            t_in = 0
            t_out = 0
            for ev in prov.stream(messages, system_prompt=self.system_prompt):
                if ev.delta_text:
                    clean_delta = sanitize_stream_chunk(ev.delta_text)
                    if not clean_delta:
                        continue
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t0) * 1000.0
                    chunks.append(clean_delta)
                    if on_delta:
                        on_delta(clean_delta)
                    for sent in sbuf.push(clean_delta):
                        sentences.append(sent)
                        if on_sentence:
                            on_sentence(sent)
                if ev.done:
                    t_in = ev.tokens_in
                    t_out = ev.tokens_out
            return t_in, t_out

        try:
            tokens_in, tokens_out = _consume(selected)
        except Exception as exc:
            if selected is self.fallback_provider:
                raise
            logger.warning("Fallback %s -> %s após erro: %s", selected.provider_name,
                           self.fallback_provider.provider_name, exc)
            used_fallback = True
            fallback_reason = str(exc)
            # Se falhou antes de emitir texto, executa fallback completo.
            if not chunks:
                selected = self.fallback_provider
                t0 = time.perf_counter()
                ttft_ms = None
                sbuf = SentenceBuffer()
                tokens_in, tokens_out = _consume(selected)

        tail = sbuf.flush()
        if tail:
            sentences.append(tail)
            if on_sentence:
                on_sentence(tail)

        raw_text = "".join(chunks).strip()
        guard_report = validate_and_sanitize_reply(raw_text, self.persona)
        full_text = guard_report.text
        total_ms = (time.perf_counter() - t0) * 1000.0
        final_ttft = ttft_ms if ttft_ms is not None else total_ms

        self.memory.add("assistant", full_text)
        if self.enable_fast_path and not used_fallback and guard_report.ok:
            self.quick_reply_cache.remember(cleaned, full_text, dec_res)
        self.budget_guard.record_usage(
            provider=selected.provider_name,
            model=selected.model_name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            estimated_usd=0.0,
            latency_ms=round(total_ms, 2),
            blocked=False,
            reason=f"fallback:{fallback_reason}" if used_fallback else "",
        )

        return ResponseResult(
            text=full_text,
            provider=selected.provider_name,
            model=selected.model_name,
            ttft_ms=round(final_ttft, 2),
            latency_ms=round(total_ms, 2),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            estimated_usd=0.0,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason,
            sentences=sentences,
            decision=dec_res,
            route="llm",
            cache_hit=False,
            decision_ms=round(dec_res.latency_ms, 4),
            persona_id=self.persona.id,
            reaction_state=react_state,
            guardrail_violations=guard_report.violations,
        )


def serialize_result(res: ResponseResult) -> dict[str, Any]:
    return {
        "text": res.text,
        "provider": res.provider,
        "model": res.model,
        "ttft_ms": res.ttft_ms,
        "latency_ms": res.latency_ms,
        "tokens_in": res.tokens_in,
        "tokens_out": res.tokens_out,
        "estimated_usd": res.estimated_usd,
        "used_fallback": res.used_fallback,
        "fallback_reason": res.fallback_reason,
        "sentences": res.sentences,
        "route": res.route,
        "cache_hit": res.cache_hit,
        "decision_ms": res.decision_ms,
        "persona_id": res.persona_id,
        "guardrail_violations": res.guardrail_violations,
        "reaction_state": (
            res.reaction_state.model_dump(mode="json") if res.reaction_state else None
        ),
        "decision": res.decision.model_dump(mode="json") if res.decision else None,
    }
