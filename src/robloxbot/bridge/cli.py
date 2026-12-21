"""CLI para subir a ponte local FastAPI -> Roblox Studio (robloxbot-bridge)."""

from __future__ import annotations

import argparse

from robloxbot.bridge.server import create_app
from robloxbot.core.config import load_settings
from robloxbot.engines.response.router import ResponseEngine


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sobe a ponte local FastAPI (127.0.0.1:8787).")
    p.add_argument("--host", default=None, help="Host local (padrão do settings/env: 127.0.0.1).")
    p.add_argument("--port", type=int, default=None, help="Porta local (padrão: 8787).")
    p.add_argument(
        "--with-llm",
        action="store_true",
        help="Acopla ResponseEngine para habilitar POST /npc/chat.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    host = args.host or settings.bridge.host
    port = args.port or settings.bridge.port
    engine = ResponseEngine(settings) if args.with_llm else None
    app = create_app(response_engine=engine)

    import uvicorn

    print(f"Ponte local ativa em http://{host}:{port} (Ctrl+C para sair)")
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
