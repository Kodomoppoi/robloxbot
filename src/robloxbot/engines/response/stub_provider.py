"""Provedor offline instantâneo (fallback e testes sem chave/internet)."""

from __future__ import annotations

from collections.abc import Iterator

from robloxbot.engines.response.base import ChatMessage, StreamEvent


class LocalStubLLMProvider:
    """Gera respostas rápidas em PT-BR com streaming simulado por frase."""

    provider_name = "local_stub"
    model_name = "stub-ptbr-v1"

    def _pick_reply(self, user_text: str) -> str:
        low = user_text.lower()
        if any(w in low for w in ("oi", "olá", "ola", "e aí", "eaí", "salve", "bom dia", "boa")):
            return "Opa! Estou online e pronto para conversar. Como está indo por aí?"
        if any(w in low for w in ("nome", "quem é", "quem e")):
            return "Eu sou o Caderno, seu bot modular rodando em modo local agora."
        if any(w in low for w in ("tchau", "falou", "até", "ate")):
            return "Até mais! Quando quiser testar de novo é só chamar."
        if any(w in low for w in ("rápido", "rapido", "latência", "latencia", "velocidade")):
            return (
                "Sem rede eu respondo quase na hora! "
                "Com Gemini ou Colab eu fico bem mais criativo."
            )
        return f"Recebi sua mensagem: {user_text}. Configure Gemini ou Colab para respostas livres!"

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        del system_prompt
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "olá")
        reply = self._pick_reply(last_user)
        # Entrega em dois pedaços para exercitar SentenceBuffer em testes offline.
        tokens = reply.split(" ")
        mid = max(1, len(tokens) // 2)
        yield StreamEvent(
            delta_text=" ".join(tokens[:mid]) + (" " if mid < len(tokens) else ""),
            provider=self.provider_name,
            model=self.model_name,
        )
        if mid < len(tokens):
            yield StreamEvent(
                delta_text=" ".join(tokens[mid:]),
                provider=self.provider_name,
                model=self.model_name,
            )
        yield StreamEvent(
            done=True,
            tokens_in=max(1, len(last_user) // 4),
            tokens_out=max(1, len(reply) // 4),
            provider=self.provider_name,
            model=self.model_name,
        )
