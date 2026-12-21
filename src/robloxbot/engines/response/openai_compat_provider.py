"""Adaptador streaming SSE para servidores OpenAI-compatible (ex.: Llama 3.2 3B no Colab)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx

from robloxbot.engines.response.base import ChatMessage, StreamEvent


def parse_sse_line(line: str) -> tuple[str, bool]:
    """Extrai delta de texto de uma linha SSE no formato OpenAI chat.completions."""
    stripped = line.strip()
    if not stripped or not stripped.startswith("data:"):
        return "", False
    payload = stripped[5:].strip()
    if payload == "[DONE]":
        return "", True
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return "", False
    choices = data.get("choices") or []
    if not choices:
        return "", False
    delta = choices[0].get("delta") or {}
    return str(delta.get("content") or ""), False


class OpenAICompatLLMProvider:
    """Conecta a um servidor remoto no Google Colab (Llama 3.2 3B / llama-server).

    Reutiliza uma única instância ``httpx.Client`` (HTTP keep-alive) para eliminar
    ~400 ms de handshake TCP+TLS por turno.
    """

    provider_name = "colab"

    def __init__(
        self,
        base_url: str,
        *,
        model_name: str = "llama3.2:3b",
        timeout_sec: float = 45.0,
        enabled: bool = True,
        keep_alive: int | str = -1,
        temperature: float = 0.35,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.timeout_sec = timeout_sec
        self.enabled = enabled
        self.keep_alive = keep_alive
        self.temperature = temperature
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                timeout=self.timeout_sec,
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            self._client.close()
        self._client = None

    def warmup(self) -> float:
        """Aquece o modelo no Ollama/Colab com keep_alive=-1 para evitar descarga em 5 min."""
        if not self.enabled or not self.base_url:
            raise RuntimeError("Colab não está habilitado/configurado.")
        import time

        root_url = self.base_url.removesuffix("/v1/chat/completions").rstrip("/")
        t0 = time.perf_counter()
        resp = self._get_client().post(
            f"{root_url}/api/generate",
            json={
                "model": self.model_name,
                "prompt": "ok",
                "keep_alive": self.keep_alive,
                "stream": False,
                "options": {"num_predict": 1},
            },
        )
        resp.raise_for_status()
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        if not self.enabled:
            raise RuntimeError(
                "Worker do Google Colab está desligado (CLOUD_ENABLED=false no .env)."
            )
        if not self.base_url:
            raise RuntimeError(
                "CLOUD_WORKER_URL vazio. Suba cloud/colab_llama_server.ipynb e preencha no .env."
            )

        url = (
            self.base_url
            if self.base_url.endswith("/v1/chat/completions")
            else f"{self.base_url}/v1/chat/completions"
        )
        payload = {
            "model": self.model_name,
            "stream": True,
            "temperature": self.temperature,
            "max_tokens": 80,
            "keep_alive": self.keep_alive,
            "messages": [
                {"role": "system", "content": system_prompt},
                *[{"role": m.role, "content": m.content} for m in messages],
            ],
        }

        emitted = 0
        client = self._get_client()
        with client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                text, done = parse_sse_line(line)
                if done:
                    break
                if text:
                    emitted += len(text)
                    yield StreamEvent(
                        delta_text=text,
                        provider=self.provider_name,
                        model=self.model_name,
                    )

        approx_in = max(1, sum(len(m.content) for m in messages) // 4)
        yield StreamEvent(
            done=True,
            tokens_in=approx_in,
            tokens_out=max(1, emitted // 4),
            provider=self.provider_name,
            model=self.model_name,
        )
