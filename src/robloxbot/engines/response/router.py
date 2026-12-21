"""Orquestrador do motor de resposta (memória curta + BudgetGuard + streaming + fallback)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import AppSettings, resolve_project_root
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
    """Constrói system prompt enxuto a partir de config/personas/default.yaml."""
    root = resolve_project_root()
    target = persona_path or (root / "config" / "personas" / "default.yaml")
    if not target.is_file():
        return (
            "Você é um NPC amigável e bem-humorado do Roblox. "
            "Responda em português do Brasil em 1 a 2 frases curtas, sem markdown nem emojis."
        )
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    name = data.get("name", "Caderno")
    role = data.get("role", "NPC amigável do Roblox")
    rules = data.get("style_rules") or []
    rules_txt = " ".join(str(r) for r in rules)
    return f"Você se chama {name}. Papel: {role}. Regras: {rules_txt}".strip()


def build_provider(name: str, settings: AppSettings) -> LLMProvider:
    """Instancia o provedor pelo nome lógico ('gemini', 'colab' ou 'local_stub')."""
    key = name.strip().lower()
    if key == "gemini":
        return GeminiLLMProvider(model_name=settings.response.model)
    if key in {"colab", "ollama", "remote"}:
        return OpenAICompatLLMProvider(
            base_url=settings.cloud.worker_url,
            model_name="llama-3.2-3b-instruct",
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
    ) -> None:
        self.settings = settings
        self.provider: LLMProvider = provider or build_provider(
            settings.response.provider, settings
        )
        self.fallback_provider: LLMProvider = fallback_provider or LocalStubLLMProvider()
        self.budget_guard = budget_guard or BudgetGuard(
            settings.budget,
            fallback_provider=self.fallback_provider.provider_name,
            log_path=resolve_project_root() / settings.budget.usage_log_file,
        )
        self.memory = ShortTermMemory(max_turns=settings.response.short_memory_turns)
        self.system_prompt = system_prompt or load_system_prompt(
            resolve_project_root() / settings.app.persona_file
        )

    def set_provider(self, provider_name: str) -> None:
        self.provider = build_provider(provider_name, self.settings)

    def respond_stream(
        self,
        user_text: str,
        *,
        on_delta: Callable[[str], None] | None = None,
        on_sentence: Callable[[str], None] | None = None,
    ) -> ResponseResult:
        cleaned = user_text.strip()
        if not cleaned:
            raise ValueError("Mensagem vazia não pode ser enviada ao motor de resposta.")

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
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t0) * 1000.0
                    chunks.append(ev.delta_text)
                    if on_delta:
                        on_delta(ev.delta_text)
                    for sent in sbuf.push(ev.delta_text):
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

        full_text = "".join(chunks).strip()
        total_ms = (time.perf_counter() - t0) * 1000.0
        final_ttft = ttft_ms if ttft_ms is not None else total_ms

        self.memory.add("assistant", full_text)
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
    }
