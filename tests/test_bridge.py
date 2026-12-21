"""Testes offline da ponte local FastAPI (balão de fala + andar simples)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from robloxbot.bridge.cli import build_parser
from robloxbot.bridge.server import create_app
from robloxbot.bridge.state import NpcBridgeState, estimate_speech_duration_sec
from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import BudgetSettings, load_settings
from robloxbot.engines.response.router import ResponseEngine


def test_bridge_health_speak_move_and_polling_order() -> None:
    state = NpcBridgeState(connected_window_sec=5.0)
    app = create_app(state)
    client = TestClient(app)

    h0 = client.get("/health").json()
    assert h0["ok"] is True
    assert h0["studio_connected"] is False
    assert h0["latest_seq"] == 0

    r_spk = client.post("/npc/speak", json={"text": "Olá Roblox!", "emotion": "happy"})
    assert r_spk.status_code == 200
    seq1 = r_spk.json()["packet"]["seq"]
    assert seq1 == 1

    r_mv = client.post("/npc/move", json={"action": "walk_front"})
    assert r_mv.status_code == 200
    assert r_mv.json()["packet"]["gesture"] == "walk_front"

    # Ação inválida deve ser rejeitada pela validação Pydantic (422)
    assert client.post("/npc/move", json={"action": "backflip"}).status_code == 422

    # Poll inicial entrega os 2 pacotes em ordem e marca Studio como conectado
    nxt = client.get("/npc/next?since=0").json()
    assert nxt["latest_seq"] == 2
    assert [p["seq"] for p in nxt["packets"]] == [1, 2]
    assert client.get("/health").json()["studio_connected"] is True

    # Poll subsequente com since=2 retorna vazio
    nxt2 = client.get("/npc/next?since=2").json()
    assert nxt2["packets"] == []

    # Limpar fila preserva sequência monotônica
    assert client.post("/npc/clear").json()["latest_seq"] == 2


def test_bridge_chat_endpoint_uses_fast_path_and_enqueues_bubble(tmp_path: Path) -> None:
    settings = load_settings(apply_env_overrides=False)
    guard = BudgetGuard(BudgetSettings(daily_usd_cap=0.0), log_path=tmp_path / "usage.jsonl")
    engine = ResponseEngine(settings, budget_guard=guard, enable_fast_path=True)
    state = NpcBridgeState()
    client = TestClient(create_app(state, response_engine=engine))

    res = client.post("/npc/chat", json={"text": "Oi!"})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["route"] == "cache"
    assert body["packet"]["speech_text"] == body["reply"]


def test_bridge_chat_returns_503_when_no_engine() -> None:
    client = TestClient(create_app(NpcBridgeState()))
    assert client.post("/npc/chat", json={"text": "Oi"}).status_code == 503


def test_estimate_speech_duration_bounds() -> None:
    assert estimate_speech_duration_sec("") == 0.0
    assert estimate_speech_duration_sec("Oi") >= 2.5
    assert estimate_speech_duration_sec("x" * 500) <= 12.0


def test_bridge_cli_parser() -> None:
    args = build_parser().parse_args(["--port", "8790", "--with-llm"])
    assert args.port == 8790
    assert args.with_llm is True
