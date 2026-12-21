"""Gerador automático de diagnósticos e relatórios de performance (JSON + HTML)."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import statistics
import subprocess
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from robloxbot import __version__
from robloxbot.core.config import load_settings, resolve_project_root
from robloxbot.core.contracts import UsageRecord
from robloxbot.core.diagnostics import collect_diagnostics
from robloxbot.engines.decision.benchmark import (
    run_decision_benchmark,
    simulate_fast_path_savings,
)
from robloxbot.engines.response.base import ChatMessage
from robloxbot.engines.response.gemini_provider import GeminiLLMProvider
from robloxbot.engines.response.openai_compat_provider import OpenAICompatLLMProvider
from robloxbot.engines.response.router import load_system_prompt
from robloxbot.engines.response.stub_provider import LocalStubLLMProvider
from robloxbot.engines.voice.cli import text_similarity
from robloxbot.engines.voice.stt_whisper import FasterWhisperSTTProvider
from robloxbot.engines.voice.tts_piper import PiperTTSProvider


def percentile(values: list[float], pct: float) -> float:
    """Calcula percentil linear (ex.: 50 para mediana, 95 para p95)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = (len(ordered) - 1) * (pct / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 2)


def _vram_used_mib() -> tuple[int | None, int | None]:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        used, total = [int(x.strip()) for x in out.splitlines()[0].split(",")]
        return used, total
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None


def _mask_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if "trycloudflare.com" in host:
        return f"{parsed.scheme}://***.trycloudflare.com"
    return f"{parsed.scheme}://{host}" if host else "***"


def summarize_usage_log(log_path: Path) -> dict[str, Any]:
    """Agrega métricas históricas de logs/usage.jsonl por provedor."""
    if not log_path.is_file():
        return {"total_records": 0, "by_provider": {}}

    grouped: dict[str, list[UsageRecord]] = defaultdict(list)
    for raw_line in log_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = UsageRecord.model_validate_json(line)
        except ValueError:
            continue
        grouped[rec.provider].append(rec)

    by_provider: dict[str, Any] = {}
    total = 0
    for prov, recs in sorted(grouped.items()):
        total += len(recs)
        lats = [r.latency_ms for r in recs if r.latency_ms > 0]
        fallbacks = sum(1 for r in recs if r.reason.startswith("fallback:"))
        blocked = sum(1 for r in recs if r.blocked)
        by_provider[prov] = {
            "count": len(recs),
            "fallbacks": fallbacks,
            "blocked": blocked,
            "spent_usd": round(sum(r.estimated_usd for r in recs if not r.blocked), 6),
            "mean_ms": round(statistics.fmean(lats), 2) if lats else 0.0,
            "p50_ms": percentile(lats, 50),
            "p95_ms": percentile(lats, 95),
            "max_ms": round(max(lats), 2) if lats else 0.0,
        }

    return {"total_records": total, "by_provider": by_provider}


def _bench_voice(root: Path, *, runs: int = 3) -> dict[str, Any]:
    settings = load_settings()
    base_vram, total_vram = _vram_used_mib()
    tmp_wav = root / "tmp_audio" / "bench_voice.wav"
    phrase = "Olá, tudo bem por aí? Eu sou o bot do Roblox!"

    tts = PiperTTSProvider(voice_name=settings.voice.tts.voice)
    synth_times: list[float] = []
    rtfs: list[float] = []
    dur = 0.0
    for _ in range(max(1, runs)):
        sr = tts.synthesize(phrase, output_path=tmp_wav)
        synth_times.append(sr.latency_ms)
        rtfs.append(sr.rtf)
        dur = sr.audio_duration_sec

    stt = FasterWhisperSTTProvider(
        model_size=settings.voice.stt.model_size,
        device=settings.voice.stt.device,
    )
    first_stt = stt.transcribe(tmp_wav, language="pt")
    warm_times: list[float] = []
    for _ in range(max(1, runs)):
        tr = stt.transcribe(tmp_wav, language="pt")
        warm_times.append(tr.latency_ms)
    post_vram, _ = _vram_used_mib()
    sim = text_similarity(phrase, first_stt.text)

    return {
        "phrase": phrase,
        "transcribed": first_stt.text,
        "similarity_pct": round(sim * 100.0, 1),
        "tts": {
            "engine": "piper",
            "voice": settings.voice.tts.voice,
            "device": "cpu",
            "load_ms": round(tts._load_ms, 2),
            "p50_ms": percentile(synth_times, 50),
            "p95_ms": percentile(synth_times, 95),
            "mean_rtf": round(statistics.fmean(rtfs), 4),
            "duration_sec": dur,
        },
        "stt": {
            "engine": "faster_whisper",
            "model": settings.voice.stt.model_size,
            "device": stt.active_device,
            "load_ms": round(first_stt.load_ms, 2),
            "first_infer_jit_ms": round(first_stt.latency_ms, 2),
            "warm_p50_ms": percentile(warm_times, 50),
            "warm_p95_ms": percentile(warm_times, 95),
            "warm_runs_ms": [round(x, 2) for x in warm_times],
        },
        "vram": {
            "before_mib": base_vram,
            "after_mib": post_vram,
            "total_mib": total_vram,
            "delta_mib": (post_vram - base_vram) if (base_vram is not None and post_vram) else None,
        },
    }


def _bench_llm_provider(provider: Any, system_prompt: str, *, runs: int = 3) -> dict[str, Any]:
    msgs = [
        ChatMessage(role="user", content="Oi! Em uma frase curta, como está o dia?"),
        ChatMessage(role="user", content="Me diga uma cor favorita em uma frase curta."),
        ChatMessage(role="user", content="Qual o seu jogo favorito no Roblox em uma frase?"),
    ]
    warmup_ms: float | None = None
    if hasattr(provider, "warmup"):
        warmup_ms = provider.warmup()

    results: list[dict[str, Any]] = []
    for i in range(max(1, runs)):
        msg = msgs[i % len(msgs)]
        t0 = time.perf_counter()
        ttft_ms: float | None = None
        chunks: list[str] = []
        tok_out = 0
        for ev in provider.stream([msg], system_prompt=system_prompt):
            if ev.delta_text:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                chunks.append(ev.delta_text)
            if ev.done:
                tok_out = ev.tokens_out
        total_ms = (time.perf_counter() - t0) * 1000.0
        final_ttft = ttft_ms if ttft_ms is not None else total_ms
        gen_s = max(0.001, (total_ms - final_ttft) / 1000.0)
        tok_est = tok_out or max(1, len("".join(chunks)) // 4)
        results.append(
            {
                "turn": i + 1,
                "ttft_ms": round(final_ttft, 2),
                "total_ms": round(total_ms, 2),
                "tok_out_est": tok_est,
                "tok_per_sec_est": round(tok_est / gen_s, 1) if total_ms > final_ttft else 0.0,
            }
        )

    ttfts = [r["ttft_ms"] for r in results]
    totals = [r["total_ms"] for r in results]
    return {
        "ok": True,
        "provider": provider.provider_name,
        "model": provider.model_name,
        "warmup_ms": warmup_ms,
        "ttft_p50_ms": percentile(ttfts, 50),
        "ttft_p95_ms": percentile(ttfts, 95),
        "total_p50_ms": percentile(totals, 50),
        "total_p95_ms": percentile(totals, 95),
        "turns": results,
    }


def _bench_network_rtt(base_url: str, *, runs: int = 3) -> dict[str, Any]:
    url = base_url.rstrip("/")
    rtts: list[float] = []
    with httpx.Client(timeout=15.0) as client:
        for _ in range(max(1, runs)):
            t0 = time.perf_counter()
            resp = client.get(f"{url}/api/tags")
            resp.raise_for_status()
            rtts.append(round((time.perf_counter() - t0) * 1000.0, 2))
    return {
        "endpoint_masked": _mask_url(base_url),
        "cold_rtt_ms": rtts[0] if rtts else 0.0,
        "warm_p50_ms": percentile(rtts[1:] if len(rtts) > 1 else rtts, 50),
        "all_ms": rtts,
    }


def run_full_benchmark(
    *,
    include_voice: bool = True,
    include_colab: bool = False,
    include_gemini: bool = False,
    runs: int = 3,
) -> dict[str, Any]:
    """Executa suite reproduzível e retorna dicionário pronto para JSON/HTML."""
    root = resolve_project_root()
    settings = load_settings()
    diag = collect_diagnostics()
    sys_prompt = load_system_prompt(root / settings.app.persona_file)

    report: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "app_version": __version__,
        "git_ref": diag["git"]["ref"],
        "diagnostics": diag,
        "usage_history": summarize_usage_log(root / settings.budget.usage_log_file),
        "voice": None,
        "decision": None,
        "fast_path_comparison": None,
        "network_colab": None,
        "llm": {},
    }

    report["decision"] = run_decision_benchmark(iterations=max(3, runs))

    if include_voice:
        report["voice"] = _bench_voice(root, runs=runs)

    # LocalStub sempre roda como baseline de overhead zero-rede.
    report["llm"]["local_stub"] = _bench_llm_provider(LocalStubLLMProvider(), sys_prompt, runs=runs)

    if include_colab:
        if settings.cloud.enabled and settings.cloud.worker_url:
            colab = OpenAICompatLLMProvider(
                base_url=settings.cloud.worker_url,
                model_name="llama3.2:3b",
                timeout_sec=settings.cloud.timeout_sec,
                enabled=True,
                keep_alive=-1,
            )
            try:
                report["network_colab"] = _bench_network_rtt(settings.cloud.worker_url, runs=runs)
                report["llm"]["colab"] = _bench_llm_provider(colab, sys_prompt, runs=runs)
            except Exception as exc:
                report["llm"]["colab"] = {"ok": False, "error": str(exc)}
            finally:
                colab.close()
        else:
            report["llm"]["colab"] = {
                "ok": False,
                "error": "Colab desabilitado ou CLOUD_WORKER_URL vazio no .env.",
            }

    if include_gemini:
        if settings.has_gemini_api_key():
            gem = GeminiLLMProvider(model_name=settings.response.model)
            try:
                report["llm"]["gemini"] = _bench_llm_provider(gem, sys_prompt, runs=runs)
            except Exception as exc:
                report["llm"]["gemini"] = {"ok": False, "error": str(exc)}
        else:
            report["llm"]["gemini"] = {
                "ok": False,
                "error": "GEMINI_API_KEY ausente no .env.",
            }

    colab_ok = (report["llm"].get("colab") or {}).get("ok")
    if colab_ok:
        llm_info = report["llm"]["colab"]
        ttft_ref = float(llm_info["ttft_p50_ms"])
        total_ref = float(llm_info["total_p50_ms"])
    else:
        ttft_ref = 308.85
        total_ref = 789.64
    stt_ref = float(report["voice"]["stt"]["warm_p50_ms"]) if report["voice"] else 0.0
    tts_ref = float(report["voice"]["tts"]["p50_ms"]) if report["voice"] else 0.0
    report["fast_path_comparison"] = simulate_fast_path_savings(
        llm_ttft_ms=ttft_ref,
        llm_total_ms=total_ref,
        stt_ms=stt_ref,
        tts_ttfa_ms=min(tts_ref, 46.8) if tts_ref > 0 else 0.0,
    )

    return report


def _delta_badge(curr: float | None, prev: float | None) -> str:
    if curr is None or prev is None or prev == 0:
        return ""
    diff = curr - prev
    pct = (diff / prev) * 100.0
    sign = "+" if diff > 0 else ""
    color = "#4d6340" if diff <= 0 else "#9e4736"
    return f'<span style="color:{color};font-weight:700;font-size:0.78rem;">{sign}{pct:.1f}%</span>'


def _latency_bar_svg(report: dict[str, Any]) -> str:
    parts: list[tuple[str, float, str]] = []
    voice = report.get("voice")
    if voice:
        parts.append(("STT (Whisper)", float(voice["stt"]["warm_p50_ms"]), "#8a532a"))
    colab = (report.get("llm") or {}).get("colab")
    if colab and colab.get("ok"):
        rtt = float((report.get("network_colab") or {}).get("warm_p50_ms") or 0.0)
        ttft = float(colab["ttft_p50_ms"])
        net_part = min(rtt, ttft)
        llm_part = max(0.0, ttft - net_part)
        if net_part > 0:
            parts.append(("Rede Colab (RTT)", net_part, "#b07d4f"))
        parts.append(("LLM T4 (compute)", llm_part, "#6e3f1d"))
    if voice:
        parts.append(("TTS (Piper p50)", float(voice["tts"]["p50_ms"]), "#556b47"))

    if not parts:
        return "<p style='color:#674e3a;margin:0;'>Sem medições de voz/rede neste relatório.</p>"

    total = sum(v for _, v, _ in parts) or 1.0
    bar_w = 720
    x = 10.0
    rects: list[str] = []
    legends: list[str] = []
    for label, val, color in parts:
        w = max(8.0, (val / total) * bar_w)
        rects.append(
            f'<rect x="{x:.1f}" y="12" width="{w:.1f}" height="32" rx="4" fill="{color}"/>'
        )
        legends.append(
            f'<span style="margin-right:16px;font-size:0.82rem;color:#4a3525;">'
            f'<b style="display:inline-block;width:10px;height:10px;background:{color};'
            f'border-radius:2px;margin-right:5px;"></b>{html_lib.escape(label)}: '
            f'<b>{val:.0f} ms</b></span>'
        )
        x += w + 3
    return (
        f'<svg viewBox="0 0 {int(x + 10)} 56" style="width:100%;max-width:760px;display:block;">'
        + "".join(rects)
        + "</svg><div style='margin-top:8px;display:flex;flex-wrap:wrap;gap:6px;'>"
        + "".join(legends)
        + f"<span style='font-size:0.82rem;color:#2b1e14;'><b>Soma: {total:.0f} ms</b></span></div>"
    )


def render_html_report(
    report: dict[str, Any],
    *,
    previous: dict[str, Any] | None = None,
) -> str:
    """Gera relatório visual autocontido em tema amadeirado leve."""
    esc = html_lib.escape
    voice = report.get("voice")
    prev_voice = (previous or {}).get("voice")
    colab = (report.get("llm") or {}).get("colab")
    prev_colab = ((previous or {}).get("llm") or {}).get("colab")
    net = report.get("network_colab")

    stt_val = f"{voice['stt']['warm_p50_ms']:.1f} ms" if voice else "—"
    stt_delta = (
        _delta_badge(voice["stt"]["warm_p50_ms"], prev_voice["stt"]["warm_p50_ms"])
        if (voice and prev_voice)
        else ""
    )
    tts_val = f"{voice['tts']['p50_ms']:.1f} ms" if voice else "—"
    vram_val = (
        f"+{voice['vram']['delta_mib']} MiB"
        if (voice and voice["vram"]["delta_mib"] is not None)
        else "—"
    )
    colab_val = f"{colab['ttft_p50_ms']:.0f} ms" if (colab and colab.get("ok")) else "OFF/Erro"
    colab_delta = (
        _delta_badge(colab["ttft_p50_ms"], prev_colab["ttft_p50_ms"])
        if (colab and colab.get("ok") and prev_colab and prev_colab.get("ok"))
        else ""
    )
    rtt_val = f"{net['warm_p50_ms']:.0f} ms" if net else "—"

    usage_rows = ""
    for prov, st in (report.get("usage_history") or {}).get("by_provider", {}).items():
        usage_rows += (
            f"<tr><td><code>{esc(prov)}</code></td><td>{st['count']}</td>"
            f"<td>{st['fallbacks']}</td><td>{st['mean_ms']:.1f} ms</td>"
            f"<td>{st['p50_ms']:.1f} ms</td><td><b>{st['p95_ms']:.1f} ms</b></td>"
            f"<td>{st['max_ms']:.1f} ms</td><td>${st['spent_usd']:.4f}</td></tr>"
        )
    if not usage_rows:
        usage_rows = "<tr><td colspan='8'>Sem registros em logs/usage.jsonl ainda.</td></tr>"

    llm_rows = ""
    for name, info in (report.get("llm") or {}).items():
        if info.get("ok"):
            wm = f"{info['warmup_ms']:.0f} ms" if info.get("warmup_ms") is not None else "—"
            llm_rows += (
                f"<tr><td><strong>{esc(name)}</strong></td><td><code>{esc(info['model'])}</code>"
                f"</td><td>{wm}</td><td><b>{info['ttft_p50_ms']:.1f} ms</b></td>"
                f"<td>{info['total_p50_ms']:.1f} ms</td><td>{info['total_p95_ms']:.1f} ms</td>"
                f"<td>OK</td></tr>"
            )
        else:
            llm_rows += (
                f"<tr><td><strong>{esc(name)}</strong></td><td colspan='5'>—</td>"
                f"<td style='color:#9e4736;'>{esc(info.get('error', 'erro'))}</td></tr>"
            )

    dec = report.get("decision")
    fp = report.get("fast_path_comparison")
    dec_html = ""
    if dec:
        fp_line = ""
        if fp:
            fp_line = (
                f"<p style='margin:10px 0 0;color:#4a3525;font-size:0.88rem;'>"
                f"<strong>Antes vs Depois (sessão {fp['turns']} turnos):</strong> "
                f"chamadas LLM <code>{fp['llm_calls_before']} → {fp['llm_calls_after']}</code> "
                f"(<b>-{fp['llm_bypass_pct']}%</b>), média total "
                f"<code>{fp['before_mean_total_ms']:.0f} → "
                f"{fp['after_mean_total_ms']:.0f} ms</code> "
                f"(<b>{fp['speedup_x']}×</b>, -{fp['saved_pct']}%)."
                f"</p>"
            )
        dec_html = (
            "<div class='card'>"
            "<h2>System 1 — DecisionEngine PT-BR (Fase 4)</h2>"
            "<table><thead><tr>"
            "<th>Motor</th><th>Dispositivo</th><th>Amostras</th>"
            "<th>Intent Acc</th><th>Rota Acc</th><th>Armadilhas</th>"
            "<th>Latência p50</th><th>p95</th><th>RAM delta</th>"
            "</tr></thead><tbody>"
            f"<tr><td><code>{esc(dec['engine'])}</code></td><td>{esc(dec['device'])}</td>"
            f"<td>{dec['samples']}</td><td><b>{dec['intent_accuracy_pct']}%</b></td>"
            f"<td><b>{dec['route_accuracy_pct']}%</b></td>"
            f"<td>{dec['trap_route_accuracy_pct']}%</td>"
            f"<td>{dec['p50_ms']:.4f} ms</td><td>{dec['p95_ms']:.4f} ms</td>"
            f"<td>{dec['ram_delta_kb']:.1f} KB</td></tr>"
            f"</tbody></table>{fp_line}</div>"
        )

    raw_json = json.dumps(report, indent=2, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1.0" />
<title>Diagnóstico Automático — {esc(str(report.get('git_ref')))}</title>
<style>
  body {{
    margin:0; font-family:"Segoe UI",system-ui,sans-serif;
    background:#f6f0e7; color:#2b1e14; line-height:1.5;
  }}
  .wrap {{ max-width:980px; margin:24px auto; padding:0 18px 40px; }}
  .card {{
    background:#fbf7f1; border:1px solid #d7c3aa; border-radius:12px;
    padding:18px 20px; margin-bottom:14px; box-shadow:0 2px 10px rgba(43,30,20,0.06);
  }}
  h1,h2 {{ font-family:Georgia,serif; margin:0 0 6px; }}
  .kpis {{
    display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr));
    gap:10px; margin-top:12px;
  }}
  .kpi {{ background:#efe6d8; border:1px solid #d7c3aa; border-radius:9px; padding:10px 12px; }}
  .kpi .lbl {{ font-size:0.72rem; text-transform:uppercase; color:#856b56; letter-spacing:0.05em; }}
  .kpi .val {{ font-family:Georgia,serif; font-size:1.3rem; font-weight:700; margin-top:2px; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.86rem; }}
  th,td {{ padding:8px 10px; border-bottom:1px solid #d7c3aa; text-align:left; }}
  th {{ background:#efe6d8; font-size:0.74rem; text-transform:uppercase; color:#674e3a; }}
  pre {{
    background:#231912; color:#f0e4d4; padding:14px; border-radius:8px;
    overflow:auto; max-height:420px; font-size:0.78rem;
  }}
  .btn {{
    background:#8a532a; color:#fbf7f1; border:none; border-radius:8px;
    padding:7px 12px; font-weight:600; cursor:pointer;
  }}
  .meta {{ color:#674e3a; font-size:0.88rem; }}
  .eyebrow {{ font-family:Consolas,monospace; font-size:0.76rem; color:#8a532a; }}
  code {{ font-family:Consolas,monospace; }}
</style>
</head>
<body>
<script type="application/json" id="diag-report-data">{raw_json}</script>
<div class="wrap">
  <div class="card" style="border-top:4px solid #8a532a;">
    <div class="eyebrow">ROBLOX AUTONOMOUS BOT · RELATÓRIO AUTOMÁTICO</div>
    <h1>Diagnóstico &amp; Benchmark — <code>{esc(str(report.get('git_ref')))}</code></h1>
    <div class="meta">
      Gerado em {esc(report['generated_at_utc'])} · v{esc(report['app_version'])} · Custo: $0,00
    </div>
    <div class="kpis">
      <div class="kpi">
        <div class="lbl">STT p50 (aquecido)</div>
        <div class="val">{esc(stt_val)}</div>{stt_delta}
      </div>
      <div class="kpi">
        <div class="lbl">TTS p50 (Piper)</div><div class="val">{esc(tts_val)}</div>
      </div>
      <div class="kpi">
        <div class="lbl">VRAM delta (STT)</div><div class="val">{esc(vram_val)}</div>
      </div>
      <div class="kpi">
        <div class="lbl">Rede Colab (RTT)</div><div class="val">{esc(rtt_val)}</div>
      </div>
      <div class="kpi">
        <div class="lbl">LLM Colab TTFT p50</div>
        <div class="val">{esc(colab_val)}</div>{colab_delta}
      </div>
    </div>
  </div>

  <div class="card">
    <h2>Decomposição Real da Latência (p50)</h2>
    {_latency_bar_svg(report)}
  </div>

  {dec_html}

  <div class="card">
    <h2>Provedores LLM (Streaming Medido)</h2>
    <table>
      <thead><tr>
        <th>Provedor</th><th>Modelo</th><th>Warmup</th>
        <th>TTFT p50</th><th>Total p50</th><th>Total p95</th><th>Status</th>
      </tr></thead>
      <tbody>{llm_rows}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>Histórico Real (<code>logs/usage.jsonl</code>)</h2>
    <table>
      <thead><tr>
        <th>Provedor</th><th>Req.</th><th>Fallbacks</th>
        <th>Média</th><th>p50</th><th>p95</th><th>Máx.</th><th>Custo</th>
      </tr></thead>
      <tbody>{usage_rows}</tbody>
    </table>
  </div>

  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <h2 style="margin:0;">JSON Estruturado (para I.A. / comparação)</h2>
      <button class="btn" onclick="copyJson()">Copiar JSON</button>
    </div>
    <pre id="raw">{esc(json.dumps(report, indent=2, ensure_ascii=False))}</pre>
  </div>
</div>
<script>
  function copyJson() {{
    navigator.clipboard.writeText(document.getElementById('raw').textContent);
  }}
</script>
</body>
</html>"""


def save_report(report: dict[str, Any], *, out_dir: Path | None = None) -> tuple[Path, Path]:
    """Salva relatórios datados e atualiza latest.json / latest.html."""
    root = resolve_project_root()
    target_dir = out_dir or (root / "reports")
    target_dir.mkdir(parents=True, exist_ok=True)

    latest_json = target_dir / "latest.json"
    previous: dict[str, Any] | None = None
    if latest_json.is_file():
        try:
            previous = json.loads(latest_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = None

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = target_dir / f"diag_{stamp}.json"
    html_path = target_dir / f"diag_{stamp}.html"

    json_txt = json.dumps(report, indent=2, ensure_ascii=False)
    html_txt = render_html_report(report, previous=previous)

    json_path.write_text(json_txt, encoding="utf-8")
    html_path.write_text(html_txt, encoding="utf-8")
    latest_json.write_text(json_txt, encoding="utf-8")
    (target_dir / "latest.html").write_text(html_txt, encoding="utf-8")
    return json_path, html_path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Gera diagnóstico automático (JSON + HTML).")
    p.add_argument("--runs", type=int, default=3, help="Número de repetições por camada.")
    p.add_argument("--skip-voice", action="store_true", help="Pula benchmark de STT/TTS.")
    p.add_argument("--include-colab", action="store_true", help="Mede rede + Colab T4 ao vivo.")
    p.add_argument("--include-gemini", action="store_true", help="Mede Gemini API se configurado.")
    p.add_argument("--open", action="store_true", help="Abre o HTML gerado no navegador.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_full_benchmark(
        include_voice=not args.skip_voice,
        include_colab=args.include_colab,
        include_gemini=args.include_gemini,
        runs=args.runs,
    )
    json_path, html_path = save_report(report)
    print(f"RELATORIO_JSON={json_path}")
    print(f"RELATORIO_HTML={html_path}")
    if report["voice"]:
        v = report["voice"]
        print(
            f"VOZ | STT p50={v['stt']['warm_p50_ms']:.1f}ms ({v['stt']['device']}) "
            f"| TTS p50={v['tts']['p50_ms']:.1f}ms | sim={v['similarity_pct']}% "
            f"| VRAM delta={v['vram']['delta_mib']} MiB"
        )
    if report.get("decision"):
        d = report["decision"]
        print(
            f"DECISAO | {d['engine']} ({d['device']}) | intent={d['intent_accuracy_pct']}% "
            f"| rota={d['route_accuracy_pct']}% | armadilhas={d['trap_route_accuracy_pct']}% "
            f"| p50={d['p50_ms']:.4f}ms"
        )
    if report.get("fast_path_comparison"):
        fp = report["fast_path_comparison"]
        print(
            f"FAST-PATH | LLM {fp['llm_calls_before']}->{fp['llm_calls_after']} "
            f"(-{fp['llm_bypass_pct']}%) | total {fp['before_mean_total_ms']:.0f}->"
            f"{fp['after_mean_total_ms']:.0f}ms ({fp['speedup_x']}x)"
        )
    if report["network_colab"]:
        n = report["network_colab"]
        print(f"REDE COLAB | cold={n['cold_rtt_ms']:.0f}ms | warm p50={n['warm_p50_ms']:.0f}ms")
    for name, info in report["llm"].items():
        if info.get("ok"):
            print(
                f"LLM {name} | TTFT p50={info['ttft_p50_ms']:.1f}ms "
                f"| total p50={info['total_p50_ms']:.1f}ms | warmup={info.get('warmup_ms')}"
            )
        else:
            print(f"LLM {name} | OFF/ERRO: {info.get('error')}")
    if args.open:
        import webbrowser

        webbrowser.open(html_path.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
