"""Checkpoint interativo de diagnóstico local da Fase 1 (sem tocar na rede/API)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from robloxbot import __version__
from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import load_settings, resolve_project_root
from robloxbot.core.contracts import DecisionResult, VoiceInput
from robloxbot.core.event_bus import EventBus


def _run_cmd(args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _detect_roblox_studio() -> str | None:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "Versions",
        Path("C:/Program Files (x86)/Roblox/Versions"),
        Path("C:/Program Files/Roblox/Versions"),
    ]
    for base in candidates:
        if base.is_dir():
            for exe in base.rglob("RobloxStudioBeta.exe"):
                return str(exe)
    return None


def _check_git_ignored(root: Path, rel_path: str) -> bool:
    if not (root / ".git").exists():
        return False
    proc = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", "--no-index", rel_path],
        check=False,
        timeout=5,
    )
    return proc.returncode == 0


def _smoke_test_core() -> dict[str, Any]:
    """Executa um ciclo curto offline: VoiceInput -> EventBus -> DecisionResult -> BudgetGuard."""
    bus = EventBus()
    received: list[str] = []

    def on_voice(event: VoiceInput) -> None:
        received.append(event.text)

    bus.subscribe("voice.input", on_voice)
    sample = VoiceInput(source="text", text="oi, teste de checkpoint!")
    report = bus.publish_sync("voice.input", sample)

    decision = DecisionResult(
        input_id=sample.id,
        engine="rule",
        intent="greeting",
        emotion="happy",
        gesture="wave",
        route="cache",
        confidence=0.95,
        latency_ms=0.2,
    )

    with tempfile.TemporaryDirectory() as tmp:
        settings = load_settings(apply_env_overrides=False)
        guard = BudgetGuard(
            settings.budget,
            fallback_provider=settings.response.fallback_provider,
            log_path=Path(tmp) / "usage.jsonl",
        )
        paid_check = guard.check_allowed("gemini_paid", estimated_usd=0.01)
        free_check = guard.check_allowed("local_stub", estimated_usd=0.0)

    ok = (
        report.delivered == 1
        and not report.errors
        and received == [sample.text]
        and decision.route == "cache"
        and not paid_check.allowed
        and free_check.allowed
    )
    return {
        "ok": ok,
        "event_delivered": report.delivered,
        "event_errors": len(report.errors),
        "paid_blocked": not paid_check.allowed,
        "free_allowed": free_check.allowed,
    }


def collect_diagnostics() -> dict[str, Any]:
    root = resolve_project_root()
    settings = load_settings()

    disk_e = shutil.disk_usage(root.anchor) if Path(root.anchor).exists() else None
    nvidia = _run_cmd(
        ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"]
    )
    git_tag = _run_cmd(["git", "-C", str(root), "describe", "--tags", "--always"])

    guard = BudgetGuard(
        settings.budget,
        fallback_provider=settings.response.fallback_provider,
        log_path=root / settings.budget.usage_log_file,
    )
    snap = guard.snapshot()

    return {
        "version": __version__,
        "project_root": str(root),
        "python": {
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "in_venv": sys.prefix != sys.base_prefix,
            "platform": platform.platform(),
        },
        "hardware": {
            "gpu": nvidia or "não detectada",
            "disk_free_gb": round(disk_e.free / (1024**3), 1) if disk_e else None,
            "ffmpeg": shutil.which("ffmpeg") is not None,
            "roblox_studio": _detect_roblox_studio(),
        },
        "git": {
            "version": _run_cmd(["git", "--version"]),
            "ref": git_tag,
            "env_ignored": _check_git_ignored(root, ".env"),
            "logs_ignored": _check_git_ignored(root, "logs/usage.jsonl"),
            "audio_ignored": _check_git_ignored(root, "tmp_audio/sample.wav"),
            "models_ignored": _check_git_ignored(root, "models/voice.onnx"),
            "exe_ignored": _check_git_ignored(root, "dist/robloxbot.exe"),
        },
        "config": {
            "stt_provider": settings.voice.stt.provider,
            "tts_provider": settings.voice.tts.provider,
            "decision_provider": settings.decision.provider,
            "response_provider": settings.response.provider,
            "response_model": settings.response.model,
            "cloud_enabled": settings.cloud.enabled,
            "daily_usd_cap": settings.budget.daily_usd_cap,
            "allow_paid_providers": settings.budget.allow_paid_providers,
            "gemini_api_key_present": settings.has_gemini_api_key(),
            "bridge_endpoint": f"http://{settings.bridge.host}:{settings.bridge.port}",
        },
        "budget_today": {
            "day_utc": snap.day_utc,
            "spent_usd": snap.spent_usd,
            "tokens_used": snap.tokens_used,
            "requests_allowed": snap.requests_allowed,
            "requests_blocked": snap.requests_blocked,
        },
        "smoke_test": _smoke_test_core(),
    }


def _print_human(report: dict[str, Any]) -> None:
    print(f"=== Roblox Autonomous Bot v{report['version']} — Diagnóstico (Fase 1) ===")
    py = report["python"]
    hw = report["hardware"]
    gt = report["git"]
    cfg = report["config"]
    bd = report["budget_today"]
    sm = report["smoke_test"]

    print(f"Projeto:        {report['project_root']}")
    print(f"Python:         {py['version']} | venv={py['in_venv']} | {py['executable']}")
    print(f"GPU:            {hw['gpu']}")
    print(f"Disco livre:    {hw['disk_free_gb']} GB | FFmpeg={hw['ffmpeg']}")
    print(f"Roblox Studio:  {'OK' if hw['roblox_studio'] else 'NAO ENCONTRADO'}")
    print(f"Git ref:        {gt['ref']} | {gt['version']}")
    sec_ok = all(
        [
            gt["env_ignored"],
            gt["logs_ignored"],
            gt["audio_ignored"],
            gt["models_ignored"],
            gt["exe_ignored"],
        ]
    )
    sec_label = "OK (segredos/áudios/logs/modelos/exe ignorados)" if sec_ok else "ATENÇÃO"
    key_label = "presente" if cfg["gemini_api_key_present"] else "ausente"
    print(f"Segurança Git:  {sec_label}")
    print(
        f"Stack config:   STT={cfg['stt_provider']} | TTS={cfg['tts_provider']} "
        f"| Sys1={cfg['decision_provider']} | Sys2={cfg['response_provider']} "
        f"({cfg['response_model']})"
    )
    print(
        f"Guard FinOps:   cap=${cfg['daily_usd_cap']:.2f} | pagos={cfg['allow_paid_providers']} "
        f"| cloud={cfg['cloud_enabled']} | GEMINI_KEY={key_label}"
    )
    print(
        f"Uso hoje (UTC): ${bd['spent_usd']:.6f} | tokens={bd['tokens_used']} "
        f"| ok={bd['requests_allowed']} | bloqueadas={bd['requests_blocked']}"
    )
    smoke_label = "PASS" if sm["ok"] else "FAIL"
    print(
        f"Smoke test:     {smoke_label} "
        f"(delivered={sm['event_delivered']}, paid_blocked={sm['paid_blocked']}, "
        f"free_allowed={sm['free_allowed']})"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnóstico local da Fase 1 (robloxbot).")
    parser.add_argument("--json", action="store_true", help="Imprime saída estruturada em JSON.")
    args = parser.parse_args(argv)

    report = collect_diagnostics()
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_human(report)

    return 0 if report["smoke_test"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
