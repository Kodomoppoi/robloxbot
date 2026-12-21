"""CLI / checkpoint do motor de decisão rápida (robloxbot-decide)."""

from __future__ import annotations

import argparse
import json

from robloxbot.core.config import load_settings
from robloxbot.engines.decision.adapters import build_decision_engine
from robloxbot.engines.decision.cache import QuickReplyCache


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Checkpoint CLI do DecisionEngine (System 1, CPU)."
    )
    parser.add_argument("text", help="Frase em português para classificar.")
    parser.add_argument(
        "--engine",
        default="rule",
        choices=["rule", "laya", "gliner", "gemini_decision"],
        help="Motor de decisão a testar.",
    )
    parser.add_argument("--json", action="store_true", help="Saída estruturada em JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    engine = build_decision_engine(args.engine, settings)
    cache = QuickReplyCache()
    dec = engine.classify(args.text)
    qr = cache.lookup_quick_reply(dec)

    if args.json:
        payload = dec.model_dump(mode="json")
        payload["quick_reply"] = qr.text if qr else None
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(
            f"=== {dec.engine} ({engine.device}) | {dec.latency_ms:.4f} ms ===\n"
            f"Intenção: {dec.intent} (conf={dec.confidence:.2f})\n"
            f"Emoção:   {dec.emotion} | Gesto: {dec.gesture}\n"
            f"Rota:     {dec.route}"
        )
        if qr:
            print(f"Resposta rápida ({qr.source}): {qr.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
