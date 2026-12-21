"""RuleEngine local em CPU (< 1 ms, 0 MB download, 0 VRAM) para PT-BR."""

from __future__ import annotations

import re
import time

from robloxbot.core.contracts import DecisionResult, Mood, RouteTarget
from robloxbot.engines.decision.base import INTENT_SPECS, normalize_pt

# Termos que indicam pergunta/pedido aberto que NÃO deve ser engolido pelo cache.
_SUBSTANTIVE_QUESTION_RE = re.compile(
    r"\b("
    r"como|porque|por que|pq|qual|quais|quando|onde|quem|quanto|quantos|quantas|"
    r"explica|explicar|conta|contar|fala|falar|diz|dizer|ajuda|ajudar|cria|criar|"
    r"faz|fazer|escreve|escrever|inventa|inventar|resume|resumir|sugere|sugerir|"
    r"prefere|acha|pensa|opina|historia|piada|codigo|script|luau|obby|dica"
    r")\b"
)

_TEMPORAL_RE = re.compile(r"\b(agora|hoje|ontem|amanha|esse|essa|isso|aqui|ali|la)\b")

_GREETING_UNIT = (
    r"(?:ei|oi|oie|oii|ola|opa|eai|e ai|salve|fala|fala ai|bom dia|boa tarde|boa noite|"
    r"eae|yo|hey|hello|hi)"
)
_GREETING_RE = re.compile(
    rf"^{_GREETING_UNIT}(?:\s+{_GREETING_UNIT})*"
    r"(?:\s+(?:bot|caderno|npc|amigo|mano|cara|bro|pessoal|galera|"
    r"tudo bem|tudo bom|td bem|td bom|blz|beleza|suave|tranquilo|como vai|como esta))*"
    r"(?:\s+(?:ai|por ai|hoje))?$"
)

_FAREWELL_UNIT = (
    r"(?:tchau|tchauzinho|ate mais|ate logo|ate ja|ate breve|flw|falou|valeu flw|"
    r"fui|to indo|vou nessa|vou sair|boa noite vou dormir|bye|adeus)"
)
_FAREWELL_RE = re.compile(
    rf"^{_FAREWELL_UNIT}(?:\s+{_FAREWELL_UNIT})*"
    r"(?:\s+(?:bot|caderno|npc|amigo|mano|cara|ate|ja|mais|ai))?$"
)

_STATUS_CHECK_RE = re.compile(
    r"^(?:tudo bem|tudo bom|tudo certo|tudo tranquilo|td bem|td bom|como vai|como voce esta|"
    r"como vc ta|como ce ta|como ta|ta bem|ta tudo bem|blz|beleza|suave|de boa)"
    r"(?:\s+(?:ai|por ai|hoje|bot|caderno|npc|amigo|mano|cara))?$"
)

_IDENTITY_RE = re.compile(
    r"^(?:qual (?:e )?(?:o )?seu nome|quem e voce|quem e vc|quem voce e|como voce se chama|"
    r"como vc se chama|qual seu nick|voce e um bot|vc e um bot|voce e ia|vc e ia)"
    r"(?:\s+(?:mesmo|ai|agora))?$"
)

_THANKS_RE = re.compile(
    r"^(?:obrigado|obrigada|obg|vlw|valeu|valeuzao|brigadao|brigada|muito obrigado|"
    r"muito obrigada|valeu mesmo|agradeço|agradeco|tmj|tamo junto|show valeu)"
    r"(?:\s+(?:bot|caderno|npc|amigo|mano|cara|por isso|demais|mesmo|ai))?$"
)

_COMPLIMENT_RE = re.compile(
    r"^(?:voce e (?:muito )?(?:legal|bom|top|massa|incriv(?:el)?|daora|demais|engracado|fofo|"
    r"inteligente|esperto|genial)|vc e (?:muito )?(?:legal|top|massa|daora|demais|bom)|"
    r"gostei de voce|gostei de vc|curti voce|mandou bem|parabens|arrasa|arrasou|"
    r"voce manda bem|brabo|mitou|sensacional|excelente|show de bola)"
    r"(?:\s+(?:bot|caderno|npc|amigo|mano|cara|mesmo|demais))?$"
)

_LAUGHTER_RE = re.compile(
    r"^(?:k{2,}|ha(?:ha)+h?|he(?:he)+h?|rs{2,}|hue(?:hue)+|lol|lmao|rir muito|"
    r"morri de rir|nossa que engracado|haha muito bom)$"
)

_INSULT_TEASE_RE = re.compile(
    r"\b(?:idiota|burro|chato|bobo|lixo|inutil|nojento|tonto|otario|besta|feio|horrivel|"
    r"cala a boca|vai embora|odeio voce|odeio vc|vc e ruim|voce e ruim|npc ruim|bot ruim)\b"
)

_SURPRISE_RE = re.compile(
    r"\b(?:nossa|caramba|caraca|eita|uau|wow|meu deus|serio|mentira|impossivel|"
    r"nao acredito|que susto|socorro|perigo|explodiu|bugou|caiu tudo)\b"
)

_NOISE_RE = re.compile(
    r"^(?:h+m+|a+h+|u+h+|e+h+|m+m+|um|err|tipo|sei la|\.+|\?+|!+|ok?)$"
)


class RuleEngine:
    """Classificador determinístico PT-BR em CPU (intenção, emoção, gesto e rota)."""

    engine_name = "rule"
    device = "cpu"

    def __init__(self, *, cache_confidence_threshold: float = 0.75) -> None:
        self.cache_confidence_threshold = cache_confidence_threshold

    def _result(
        self,
        *,
        input_id: str,
        intent: str,
        confidence: float,
        t0: float,
        emotion: Mood | None = None,
        gesture: str | None = None,
        route: RouteTarget | None = None,
    ) -> DecisionResult:
        spec_emotion, spec_gesture, spec_route = INTENT_SPECS[intent]
        final_route = route or spec_route
        if final_route == "cache" and confidence < self.cache_confidence_threshold:
            final_route = "llm"
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return DecisionResult(
            input_id=input_id,
            engine=self.engine_name,
            intent=intent,
            emotion=emotion or spec_emotion,
            gesture=gesture or spec_gesture,
            route=final_route,
            confidence=round(confidence, 3),
            latency_ms=round(elapsed_ms, 4),
        )

    def classify(self, text: str, *, input_id: str = "in_local") -> DecisionResult:
        t0 = time.perf_counter()
        raw = text.strip()
        norm = normalize_pt(raw)

        # Ruído puro ou pontuação sem conteúdo semântico.
        if not norm or _NOISE_RE.match(norm):
            if norm in {"ok", "o"}:
                return self._result(
                    input_id=input_id,
                    intent="ignore_noise",
                    confidence=0.65,
                    route="llm",
                    t0=t0,
                )
            return self._result(input_id=input_id, intent="ignore_noise", confidence=0.92, t0=t0)

        tokens = norm.split()
        has_question_mark = "?" in raw
        has_substantive_q = bool(_SUBSTANTIVE_QUESTION_RE.search(norm))

        # 1. Padrões curtos exatos de alta precisão (seguros para fast-path / cache).
        if _IDENTITY_RE.match(norm):
            return self._result(input_id=input_id, intent="identity_check", confidence=0.96, t0=t0)

        if _GREETING_RE.match(norm):
            # Ex.: "oi, tudo bem?" também tem saudação pura -> cache seguro.
            return self._result(input_id=input_id, intent="greeting", confidence=0.96, t0=t0)

        if _STATUS_CHECK_RE.match(norm):
            return self._result(input_id=input_id, intent="status_check", confidence=0.93, t0=t0)

        if _FAREWELL_RE.match(norm):
            return self._result(input_id=input_id, intent="farewell", confidence=0.95, t0=t0)

        if _THANKS_RE.match(norm):
            return self._result(input_id=input_id, intent="thanks", confidence=0.95, t0=t0)

        if _COMPLIMENT_RE.match(norm):
            return self._result(input_id=input_id, intent="compliment", confidence=0.91, t0=t0)

        if _LAUGHTER_RE.match(norm):
            return self._result(input_id=input_id, intent="laughter", confidence=0.92, t0=t0)

        # 2. Provocações/insultos: curtos usam resposta rápida bem-humorada; longos vão ao LLM.
        if _INSULT_TEASE_RE.search(norm):
            if len(tokens) <= 6 and not has_substantive_q:
                return self._result(
                    input_id=input_id,
                    intent="insult_tease",
                    confidence=0.88,
                    route="cache",
                    t0=t0,
                )
            return self._result(
                input_id=input_id,
                intent="insult_tease",
                confidence=0.80,
                route="llm",
                t0=t0,
            )

        # 3. Surpresa/alerta -> sempre vai ao LLM, mas já antecipa reação "surprised".
        if _SURPRISE_RE.search(norm) or (raw.endswith("!") and "!" in raw[:-1]):
            return self._result(
                input_id=input_id,
                intent="surprise_react",
                confidence=0.82,
                route="llm",
                t0=t0,
            )

        # 4. Armadilhas compostas: ex. "oi, me explica o que é lua?" ou "valeu, como pulo?"
        # -> rota obrigatoriamente 'llm' (nunca engolir pergunta aberta no cache!).
        if has_question_mark or has_substantive_q:
            emotion: Mood = "curious" if "voce" in tokens or "vc" in tokens else "thinking"
            return self._result(
                input_id=input_id,
                intent="question_open",
                emotion=emotion,
                confidence=0.84,
                route="llm",
                t0=t0,
            )

        # 5. Frase conversacional aberta -> LLM com emoção neutra-curiosa.
        return self._result(
            input_id=input_id,
            intent="statement_chat",
            confidence=0.72,
            route="llm",
            t0=t0,
        )


def is_cacheable_dynamic_query(text: str) -> bool:
    """Define se uma pergunta aberta repetida pode ser reaproveitada do cache dinâmico."""
    norm = normalize_pt(text)
    if not norm or len(norm) > 120:
        return False
    if _TEMPORAL_RE.search(norm):
        return False
    tokens = norm.split()
    return 2 <= len(tokens) <= 14
