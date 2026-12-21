"""Script executável de benchmark PT-BR do DecisionEngine (Fase 4)."""

from __future__ import annotations

import argparse
import json

from robloxbot.engines.decision.benchmark import (
    run_decision_benchmark,
    simulate_fast_path_savings,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark PT-BR do DecisionEngine (System 1).")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--llm-ttft-ms", type=float, default=308.85)
    parser.add_argument("--llm-total-ms", type=float, default=789.64)
    parser.add_argument("--stt-ms", type=float, default=191.39)
    parser.add_argument("--tts-ttfa-ms", type=float, default=46.8)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    bench = run_decision_benchmark(iterations=args.iterations)
    savings = simulate_fast_path_savings(
        llm_ttft_ms=args.llm_ttft_ms,
        llm_total_ms=args.llm_total_ms,
        stt_ms=args.stt_ms,
        tts_ttfa_ms=args.tts_ttfa_ms,
    )
    payload = {"benchmark": bench, "before_after": savings}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(
            f"Engine: {bench['engine']} ({bench['device']}) | Amostras: {bench['samples']}\n"
            f"Acurácia: intent={bench['intent_accuracy_pct']}% | "
            f"rota={bench['route_accuracy_pct']}% | "
            f"emoção={bench['emotion_accuracy_pct']}% | "
            f"armadilhas={bench['trap_route_accuracy_pct']}%\n"
            f"Latência: p50={bench['p50_ms']:.4f} ms | p95={bench['p95_ms']:.4f} ms | "
            f"RAM delta={bench['ram_delta_kb']:.1f} KB\n"
            f"Sessão 12 turnos: LLM {savings['llm_calls_before']}->{savings['llm_calls_after']} "
            f"(-{savings['llm_bypass_pct']}%) | "
            f"média total {savings['before_mean_total_ms']:.0f} -> "
            f"{savings['after_mean_total_ms']:.0f} ms "
            f"({savings['speedup_x']}x, -{savings['saved_pct']}%)"
        )
        if bench["errors"]:
            print("Erros:", bench["errors"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
