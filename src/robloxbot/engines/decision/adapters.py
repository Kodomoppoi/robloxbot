"""Adaptadores opcionais de DecisionEngine (Laya CPU, GLiNER CPU, gemini-decision-1)."""

from __future__ import annotations

import importlib.util
import os
import time

from robloxbot.core.config import AppSettings
from robloxbot.core.contracts import DecisionResult
from robloxbot.engines.decision.base import INTENT_SPECS, DecisionEngine
from robloxbot.engines.decision.rule_engine import RuleEngine

_INTENT_CRITERIA: dict[str, str] = {
    "greeting": "Saudação curta e pura (oi, olá, salve, bom dia), sem pergunta aberta.",
    "farewell": "Despedida curta (tchau, até mais, falou).",
    "thanks": "Agradecimento curto (obrigado, valeu, tmj), sem novo pedido.",
    "compliment": "Elogio curto ao bot (você é legal, mandou bem).",
    "status_check": "Pergunta simples de bem-estar (tudo bem?, como você está?).",
    "identity_check": "Pergunta sobre nome/identidade do bot (qual seu nome?, quem é você?).",
    "laughter": "Risada curta (kkkk, haha, rsrs).",
    "insult_tease": "Provocação, xingamento ou reclamação contra o bot.",
    "surprise_react": "Exclamação de surpresa, susto ou alerta (nossa!, caramba!, socorro!).",
    "ignore_noise": "Ruído, hesitação ou pontuação vazia sem significado (hmm, ..., uhh).",
    "question_open": "Pergunta ou pedido aberto que exige raciocínio ou explicação.",
    "statement_chat": "Frase conversacional aberta que merece resposta dinâmica do LLM.",
}


class LayaDecisionAdapter:
    """Adaptador opcional em CPU para Laya (~421M). Nunca baixa pesos automaticamente."""

    engine_name = "laya"
    device = "cpu"

    def __init__(self, model_path: str | None = None) -> None:
        self.model_path = model_path

    def classify(self, text: str, *, input_id: str = "in_local") -> DecisionResult:
        del text, input_id
        if importlib.util.find_spec("laya") is None:
            raise RuntimeError(
                "Pacote opcional 'laya' não instalado. "
                "Nenhum peso foi baixado automaticamente (use 'rule' para CPU 0 MB)."
            )
        raise RuntimeError(
            "LayaDecisionAdapter aguarda caminho local de pesos configurados em model_path."
        )


class GlinerDecisionAdapter:
    """Adaptador opcional em CPU para GLiNER2.5-Decide. Nunca baixa pesos automaticamente."""

    engine_name = "gliner"
    device = "cpu"

    def __init__(self, model_path: str | None = None) -> None:
        self.model_path = model_path

    def classify(self, text: str, *, input_id: str = "in_local") -> DecisionResult:
        del text, input_id
        if importlib.util.find_spec("gliner") is None:
            raise RuntimeError(
                "Pacote opcional 'gliner' não instalado. "
                "Nenhum peso foi baixado automaticamente (use 'rule' para CPU 0 MB)."
            )
        raise RuntimeError(
            "GlinerDecisionAdapter aguarda caminho local de pesos configurados em model_path."
        )


class GeminiDecisionAdapter:
    """Adaptador opcional para gemini-decision-1 (0 output tokens, requer GEMINI_API_KEY)."""

    engine_name = "gemini_decision"
    device = "cloud"

    def __init__(
        self,
        *,
        model_name: str = "gemini-decision-1",
        api_key: str | None = None,
        cache_confidence_threshold: float = 0.75,
    ) -> None:
        self.model_name = model_name
        self._api_key = api_key
        self.cache_confidence_threshold = cache_confidence_threshold
        self._client = None

    def _get_client(self):
        if self._client is not None:
            return self._client
        key = (self._api_key or os.getenv("GEMINI_API_KEY", "")).strip()
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY ausente para gemini-decision-1. "
                "Defina no .env local ou use o motor 'rule' (100% local, $0.00)."
            )
        from google import genai

        self._client = genai.Client(api_key=key)
        return self._client

    def classify(self, text: str, *, input_id: str = "in_local") -> DecisionResult:
        client = self._get_client()
        t0 = time.perf_counter()
        resp = client.decisions.create(
            model=self.model_name,
            input=text.strip(),
            questions={
                "intent": {
                    "type": "choice",
                    "instructions": (
                        "Classifique a fala de um jogador em português do Brasil "
                        "direcionada a um NPC amigável no Roblox."
                    ),
                    "criteria": _INTENT_CRITERIA,
                }
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        answer = (resp.answers or {}).get("intent")
        intent = getattr(answer, "choice", "statement_chat") or "statement_chat"
        if intent not in INTENT_SPECS:
            intent = "statement_chat"
        conf = float(getattr(answer, "confidence", 0.5) or 0.5)
        emotion, gesture, route = INTENT_SPECS[intent]
        if route == "cache" and conf < self.cache_confidence_threshold:
            route = "llm"
        return DecisionResult(
            input_id=input_id,
            engine=self.engine_name,
            intent=intent,
            emotion=emotion,
            gesture=gesture,
            route=route,
            confidence=round(max(0.0, min(1.0, conf)), 3),
            latency_ms=round(elapsed_ms, 2),
        )


def build_decision_engine(
    name: str,
    settings: AppSettings | None = None,
) -> DecisionEngine:
    """Instancia o DecisionEngine pelo nome lógico."""
    key = name.strip().lower()
    threshold = settings.decision.cache_confidence_threshold if settings else 0.75
    if key == "rule":
        return RuleEngine(cache_confidence_threshold=threshold)
    if key == "laya":
        return LayaDecisionAdapter()
    if key == "gliner":
        return GlinerDecisionAdapter()
    if key in {"gemini_decision", "gemini-decision-1", "gemini"}:
        return GeminiDecisionAdapter(cache_confidence_threshold=threshold)
    raise ValueError(f"Motor de decisão desconhecido: {name}")
