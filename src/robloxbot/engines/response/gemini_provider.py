"""Adaptador Gemini API (SDK google-genai v3+, Interactions API streaming)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from dotenv import dotenv_values

from robloxbot.core.config import resolve_project_root
from robloxbot.engines.response.base import (
    ChatMessage,
    StreamEvent,
    build_prompt_transcript,
)


def _read_gemini_key(env_path: Path | None = None) -> str:
    env_val = os.getenv("GEMINI_API_KEY", "").strip()
    if env_val:
        return env_val
    path = env_path or (resolve_project_root() / ".env")
    if path.is_file():
        file_val = dotenv_values(path).get("GEMINI_API_KEY")
        if isinstance(file_val, str) and file_val.strip():
            return file_val.strip()
    return ""


class GeminiLLMProvider:
    """Streaming real via Google Gemini Interactions API (store=False, custo $0 no free tier)."""

    provider_name = "gemini"

    def __init__(
        self,
        model_name: str = "gemini-3.1-flash-lite",
        *,
        api_key: str | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        self.model_name = model_name
        self._explicit_key = api_key
        self.timeout_sec = timeout_sec
        self._client = None

    def _get_client(self):
        if self._client is not None:
            return self._client
        key = self._explicit_key or _read_gemini_key()
        if not key:
            raise RuntimeError(
                "GEMINI_API_KEY ausente. Crie o arquivo .env (baseado em .env.example) "
                "com a chave gratuita de https://aistudio.google.com/apikey."
            )
        from google import genai

        self._client = genai.Client(api_key=key)
        return self._client

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        client = self._get_client()
        prompt = build_prompt_transcript(messages)
        tokens_in = 0
        tokens_out = 0

        for event in client.interactions.create(
            model=self.model_name,
            input=prompt,
            system_instruction=system_prompt,
            store=False,
            stream=True,
        ):
            etype = getattr(event, "event_type", "")
            if etype == "step.delta":
                delta = getattr(event, "delta", None)
                if delta is not None and getattr(delta, "type", "") == "text":
                    text = getattr(delta, "text", "") or ""
                    if text:
                        yield StreamEvent(
                            delta_text=text,
                            provider=self.provider_name,
                            model=self.model_name,
                        )
            elif etype == "interaction.completed":
                interaction = getattr(event, "interaction", None)
                usage = getattr(interaction, "usage", None) if interaction else None
                if usage is not None:
                    tokens_in = int(getattr(usage, "input_tokens", 0) or 0)
                    tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
                    if not tokens_in and not tokens_out:
                        total = int(getattr(usage, "total_tokens", 0) or 0)
                        tokens_out = total

        yield StreamEvent(
            done=True,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            provider=self.provider_name,
            model=self.model_name,
        )
