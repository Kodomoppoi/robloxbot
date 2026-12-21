"""Servidor FastAPI local (127.0.0.1:8787) para o NPC no Roblox Studio (HttpService)."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from robloxbot import __version__
from robloxbot.bridge.state import MoveAction, NpcBridgeState
from robloxbot.core.contracts import Mood
from robloxbot.engines.response.router import ResponseEngine


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    emotion: Mood = "idle"
    duration_sec: float | None = Field(default=None, ge=0.0, le=60.0)


class MoveRequest(BaseModel):
    action: MoveAction


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def create_app(
    state: NpcBridgeState | None = None,
    *,
    response_engine: ResponseEngine | None = None,
) -> FastAPI:
    """Cria a aplicação FastAPI enxuta (balão de fala + movimento simples opcional)."""
    bridge_state = state or NpcBridgeState()
    app = FastAPI(
        title="Roblox Autonomous Bot — Local Bridge",
        version=__version__,
        docs_url="/docs",
    )
    app.state.bridge = bridge_state
    app.state.response_engine = response_engine

    @app.get("/health")
    def health() -> dict[str, Any]:
        st = bridge_state.status()
        return {
            "ok": True,
            "service": "robloxbot-bridge",
            "version": __version__,
            **st,
        }

    @app.get("/npc/next")
    def npc_next(since: int = Query(default=0, ge=0)) -> dict[str, Any]:
        latest_seq, packets = bridge_state.next_since(since)
        return {
            "ok": True,
            "latest_seq": latest_seq,
            "packets": [p.model_dump(mode="json") for p in packets],
        }

    @app.post("/npc/speak")
    def npc_speak(req: SpeakRequest) -> dict[str, Any]:
        pkt = bridge_state.enqueue_speech(
            req.text,
            emotion=req.emotion,
            duration_sec=req.duration_sec,
        )
        return {"ok": True, "packet": pkt.model_dump(mode="json")}

    @app.post("/npc/move")
    def npc_move(req: MoveRequest) -> dict[str, Any]:
        pkt = bridge_state.enqueue_move(req.action)
        return {"ok": True, "packet": pkt.model_dump(mode="json")}

    @app.post("/npc/chat")
    def npc_chat(req: ChatRequest) -> dict[str, Any]:
        engine = app.state.response_engine
        if engine is None:
            raise HTTPException(
                status_code=503,
                detail="ResponseEngine não acoplado a esta instância da ponte.",
            )
        res = engine.respond_stream(req.text)
        pkt = None
        if res.text.strip():
            mood: Mood = res.reaction_state.mood if res.reaction_state else "idle"
            pkt = bridge_state.enqueue_speech(res.text, emotion=mood)
        return {
            "ok": True,
            "reply": res.text,
            "provider": res.provider,
            "route": res.route,
            "persona_id": res.persona_id,
            "packet": pkt.model_dump(mode="json") if pkt else None,
        }

    @app.post("/npc/clear")
    def npc_clear() -> dict[str, Any]:
        latest_seq = bridge_state.clear()
        return {"ok": True, "latest_seq": latest_seq}

    return app


class BackgroundBridgeServer:
    """Executa uvicorn em thread daemon para ligar/desligar a ponte direto pela GUI."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8787,
        state: NpcBridgeState | None = None,
        response_engine: ResponseEngine | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.state = state or NpcBridgeState()
        self.app = create_app(self.state, response_engine=response_engine)
        self._server = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> None:
        if self.is_running:
            return
        import uvicorn

        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        self._server = server
        self._thread = threading.Thread(target=server.run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self._server = None
        self._thread = None
