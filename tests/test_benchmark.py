"""Testes offline do gerador automático de diagnósticos e relatórios."""

from __future__ import annotations

import json
import re
from pathlib import Path

from robloxbot.core.benchmark import (
    _mask_url,
    build_parser,
    percentile,
    render_html_report,
    save_report,
    summarize_usage_log,
)


def test_percentile_calculations() -> None:
    assert percentile([], 50) == 0.0
    assert percentile([10.0], 95) == 10.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert percentile([10.0, 20.0, 30.0, 100.0], 95) > 80.0


def test_mask_url_hides_tunnel_subdomain() -> None:
    assert _mask_url("https://abc-xyz.trycloudflare.com/v1") == "https://***.trycloudflare.com"
    assert _mask_url("") == ""


def test_summarize_usage_log_groups_and_detects_fallbacks(tmp_path: Path) -> None:
    log_path = tmp_path / "usage.jsonl"
    log_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "provider": "colab",
                        "model": "llama3.2:3b",
                        "latency_ms": 740.0,
                        "estimated_usd": 0.0,
                    }
                ),
                json.dumps(
                    {
                        "provider": "colab",
                        "model": "llama3.2:3b",
                        "latency_ms": 6200.0,
                        "estimated_usd": 0.0,
                    }
                ),
                json.dumps(
                    {
                        "provider": "local_stub",
                        "model": "stub-ptbr-v1",
                        "latency_ms": 0.1,
                        "estimated_usd": 0.0,
                        "reason": "fallback:timeout",
                    }
                ),
                "{linha-quebrada",
            ]
        ),
        encoding="utf-8",
    )
    summary = summarize_usage_log(log_path)
    assert summary["total_records"] == 3
    assert summary["by_provider"]["colab"]["max_ms"] == 6200.0
    assert summary["by_provider"]["local_stub"]["fallbacks"] == 1


def test_render_and_save_html_report_embeds_valid_json(tmp_path: Path) -> None:
    report = {
        "schema_version": "1.0.0",
        "generated_at_utc": "2026-12-20T23:00:00+00:00",
        "app_version": "0.1.0",
        "git_ref": "v0.3.3-test",
        "voice": {
            "stt": {"warm_p50_ms": 165.0, "device": "cuda"},
            "tts": {"p50_ms": 110.0},
            "vram": {"delta_mib": 680},
            "similarity_pct": 100.0,
        },
        "network_colab": {"warm_p50_ms": 280.0, "cold_rtt_ms": 750.0},
        "llm": {
            "colab": {
                "ok": True,
                "model": "llama3.2:3b",
                "warmup_ms": 120.0,
                "ttft_p50_ms": 310.0,
                "total_p50_ms": 740.0,
                "total_p95_ms": 810.0,
            }
        },
        "usage_history": {"total_records": 0, "by_provider": {}},
    }
    html = render_html_report(report, previous=report)
    m = re.search(
        r'<script type="application/json" id="diag-report-data">(.*?)</script>',
        html,
        re.S,
    )
    assert m is not None
    parsed = json.loads(m.group(1))
    assert parsed["git_ref"] == "v0.3.3-test"

    j_path, h_path = save_report(report, out_dir=tmp_path)
    assert j_path.is_file()
    assert h_path.is_file()
    assert (tmp_path / "latest.json").is_file()
    assert (tmp_path / "latest.html").is_file()


def test_benchmark_cli_parser() -> None:
    args = build_parser().parse_args(["--runs", "2", "--include-colab", "--open"])
    assert args.runs == 2
    assert args.include_colab is True
    assert args.open is True
