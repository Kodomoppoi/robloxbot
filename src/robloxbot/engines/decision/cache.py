"""Cache local de respostas rápidas (persona quick_replies + cache LRU dinâmico)."""

from __future__ import annotations

import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from robloxbot.core.contracts import DecisionResult
from robloxbot.engines.behavior.persona import PersonaProfile, load_persona
from robloxbot.engines.decision.base import QuickReplyHit, normalize_pt
from robloxbot.engines.decision.rule_engine import is_cacheable_dynamic_query

DEFAULT_QUICK_REPLIES: dict[str, list[str]] = {
    "greeting": [
        "E aí! Tudo tranquilo por aí?",
        "Opa! Chegou bem na hora.",
        "Oi! Bom te ver por aqui.",
    ],
    "farewell": [
        "Até já! Vou ficar por aqui de boa.",
        "Falou! Quando quiser conversar é só chamar.",
    ],
    "thanks": [
        "Imagina! Sempre que precisar é só falar.",
        "Tamo junto! Precisando, tô por aqui.",
    ],
    "compliment": [
        "Valeu demais! Assim eu até fico sem jeito.",
        "Oba, obrigado! Você também manda muito bem.",
    ],
    "status_check": [
        "Tô ótimo e pronto pra jogar! E você?",
        "Tudo tranquilo por aqui no mapa! Como você tá?",
    ],
    "identity_check": [
        "Eu sou o Caderno, seu companheiro NPC aqui no Roblox.",
        "Pode me chamar de Caderno! Tô aqui pra conversar e jogar junto.",
    ],
    "laughter": [
        "Haha, boa! Gostei do clima.",
        "Essa foi boa mesmo!",
    ],
    "insult_tease": [
        "Eita, pegou pesado! Respira fundo e tenta de novo comigo.",
        "Ei, calma aí! Prefiro ser seu parceiro do que rival.",
    ],
}


def load_quick_replies(
    persona_path: Path | None = None,
    *,
    persona: PersonaProfile | None = None,
) -> dict[str, list[str]]:
    """Carrega quick_replies da persona (.yaml ou Obsidian .md) sobre os padrões PT-BR."""
    merged: dict[str, list[str]] = {k: list(v) for k, v in DEFAULT_QUICK_REPLIES.items()}
    profile = persona
    if profile is None and persona_path is not None and persona_path.is_file():
        profile = load_persona(persona_path)
    if profile is None:
        return merged

    persona_name = profile.name.strip()
    if persona_name and persona_name != "Caderno":
        merged["identity_check"] = [
            f"Eu sou {persona_name}, seu companheiro NPC aqui no Roblox.",
            f"Pode me chamar de {persona_name}! Tô aqui pra conversar e jogar junto.",
        ]

    for intent, lines in profile.quick_replies.items():
        cleaned = [str(item).strip() for item in lines if str(item).strip()]
        if cleaned:
            merged[str(intent)] = cleaned
    return merged


class QuickReplyCache:
    """Resolve respostas rápidas por intenção (< 0.1 ms) e cache exato normalizado."""

    def __init__(
        self,
        *,
        persona_path: Path | None = None,
        persona: PersonaProfile | None = None,
        max_entries: int = 128,
        ttl_sec: float = 900.0,
    ) -> None:
        self._quick_replies = load_quick_replies(persona_path, persona=persona)
        self._rotation: dict[str, int] = {}
        self._max_entries = max(0, max_entries)
        self._ttl_sec = max(1.0, ttl_sec)
        self._entries: OrderedDict[str, tuple[float, str, DecisionResult]] = OrderedDict()

    def set_persona(self, persona: PersonaProfile) -> None:
        """Atualiza quick replies e limpa o cache dinâmico para evitar vazamento entre personas."""
        self._quick_replies = load_quick_replies(persona=persona)
        self._rotation.clear()
        self._entries.clear()

    @property
    def dynamic_size(self) -> int:
        return len(self._entries)

    def clear_dynamic(self) -> None:
        self._entries.clear()

    def lookup_quick_reply(self, decision: DecisionResult) -> QuickReplyHit | None:
        """Retorna resposta pronta rotacionada quando rota == 'cache'."""
        if decision.route != "cache":
            return None
        t0 = time.perf_counter()
        pool = self._quick_replies.get(decision.intent)
        if not pool:
            return None
        idx = self._rotation.get(decision.intent, 0) % len(pool)
        self._rotation[decision.intent] = idx + 1
        elapsed = (time.perf_counter() - t0) * 1000.0
        return QuickReplyHit(
            text=pool[idx],
            intent=decision.intent,
            emotion=decision.emotion,
            gesture=decision.gesture,
            source="rule_quick_reply",
            latency_ms=round(elapsed, 4),
        )

    def lookup_dynamic(self, user_text: str) -> QuickReplyHit | None:
        """Busca resposta anterior do LLM para pergunta repetida normalizada."""
        if self._max_entries == 0:
            return None
        t0 = time.perf_counter()
        key = normalize_pt(user_text)
        item = self._entries.get(key)
        if item is None:
            return None
        expires_at, reply_text, dec = item
        if time.monotonic() > expires_at:
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        elapsed = (time.perf_counter() - t0) * 1000.0
        return QuickReplyHit(
            text=reply_text,
            intent=dec.intent,
            emotion=dec.emotion,
            gesture=dec.gesture,
            source="response_cache",
            latency_ms=round(elapsed, 4),
        )

    def remember(
        self,
        user_text: str,
        reply_text: str,
        decision: DecisionResult,
    ) -> bool:
        """Armazena resposta elegível do LLM no cache dinâmico em RAM."""
        if self._max_entries == 0 or not reply_text.strip():
            return False
        if not is_cacheable_dynamic_query(user_text):
            return False
        key = normalize_pt(user_text)
        expires_at = time.monotonic() + self._ttl_sec
        self._entries[key] = (expires_at, reply_text.strip(), decision)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return True

    def stats(self) -> dict[str, Any]:
        return {
            "quick_reply_intents": len(self._quick_replies),
            "dynamic_entries": len(self._entries),
            "max_entries": self._max_entries,
        }
