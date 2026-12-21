"""Testes do script de diagnóstico local (checkpoint da Fase 1)."""

from __future__ import annotations

import json

from robloxbot.core.diagnostics import collect_diagnostics, main


def test_collect_diagnostics_reports_safe_defaults() -> None:
    report = collect_diagnostics()
    assert report["smoke_test"]["ok"] is True
    assert report["smoke_test"]["paid_blocked"] is True
    assert report["smoke_test"]["free_allowed"] is True
    assert report["config"]["daily_usd_cap"] == 0.0
    assert report["git"]["env_ignored"] is True
    assert report["git"]["logs_ignored"] is True
    assert report["git"]["audio_ignored"] is True
    assert report["git"]["models_ignored"] is True
    assert report["git"]["exe_ignored"] is True


def test_diagnostics_cli_json(capsys) -> None:
    code = main(["--json"])
    assert code == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["smoke_test"]["ok"] is True
