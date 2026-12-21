"""CLI / checkpoint do motor de resposta (robloxbot-chat)."""

from __future__ import annotations

import argparse
import json

from robloxbot.core.config import load_settings
from robloxbot.engines.response.router import ResponseEngine, serialize_result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Checkpoint CLI do motor de resposta (System 2).")
    parser.add_argument("text", help="Mensagem para o bot responder.")
    parser.add_argument(
        "--provider",
        default="local_stub",
        choices=["gemini", "colab", "local_stub"],
        help="Provedor primário de resposta.",
    )
    parser.add_argument("--stream-tts", action="store_true", help="Fala cada frase com Piper.")
    parser.add_argument("--json", action="store_true", help="Saída em JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    engine = ResponseEngine(settings)
    engine.set_provider(args.provider)

    tts = None
    if args.stream_tts:
        from robloxbot.engines.voice.tts_piper import PiperTTSProvider

        tts = PiperTTSProvider(voice_name=settings.voice.tts.voice)

    def on_sentence(sentence: str) -> None:
        if tts is not None:
            tts.stream_play(sentence)

    result = engine.respond_stream(args.text, on_sentence=on_sentence)

    if args.json:
        print(json.dumps(serialize_result(result), indent=2, ensure_ascii=False))
    else:
        fb = f" (FALLBACK: {result.fallback_reason})" if result.used_fallback else ""
        print(f"=== {result.provider} / {result.model}{fb} ===")
        print(result.text)
        print(
            f"TTFT={result.ttft_ms:.1f} ms | total={result.latency_ms:.1f} ms "
            f"| tokens={result.tokens_in}->{result.tokens_out} | custo=${result.estimated_usd:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
