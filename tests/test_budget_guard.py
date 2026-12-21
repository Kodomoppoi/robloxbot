"""Testes das travas FinOps (BudgetGuard)."""

from __future__ import annotations

from pathlib import Path

import pytest

from robloxbot.core.budget_guard import BudgetExceededError, BudgetGuard
from robloxbot.core.config import BudgetSettings


def test_blocks_paid_provider_when_disallowed(tmp_path: Path) -> None:
    guard = BudgetGuard(
        BudgetSettings(daily_usd_cap=0.0, allow_paid_providers=False, daily_token_limit=10000),
        fallback_provider="local_stub",
        log_path=tmp_path / "usage.jsonl",
    )
    decision = guard.check_allowed("gemini_paid", estimated_usd=0.001, estimated_tokens=500)
    assert decision.allowed is False
    assert decision.selected_provider == "local_stub"

    with pytest.raises(BudgetExceededError):
        guard.ensure_allowed("gemini_paid", estimated_usd=0.001, estimated_tokens=500)

    snap = guard.snapshot()
    assert snap.spent_usd == 0.0
    assert snap.requests_blocked == 1
    assert snap.requests_allowed == 0


def test_enforces_daily_usd_cap_even_when_paid_allowed(tmp_path: Path) -> None:
    guard = BudgetGuard(
        BudgetSettings(daily_usd_cap=0.05, allow_paid_providers=True, daily_token_limit=50000),
        fallback_provider="ollama",
        log_path=tmp_path / "usage.jsonl",
    )
    guard.record_usage(
        provider="gemini",
        model="flash-lite",
        tokens_in=100,
        tokens_out=50,
        estimated_usd=0.04,
    )

    ok_decision = guard.check_allowed("gemini", estimated_usd=0.01, estimated_tokens=100)
    assert ok_decision.allowed is True

    over_decision = guard.check_allowed("gemini", estimated_usd=0.02, estimated_tokens=100)
    assert over_decision.allowed is False
    assert over_decision.selected_provider == "ollama"


def test_enforces_daily_token_limit_for_remote_but_allows_local(tmp_path: Path) -> None:
    guard = BudgetGuard(
        BudgetSettings(daily_usd_cap=0.0, allow_paid_providers=False, daily_token_limit=1000),
        fallback_provider="local_stub",
        log_path=tmp_path / "usage.jsonl",
    )
    guard.record_usage(
        provider="gemini",
        model="flash-lite",
        tokens_in=800,
        tokens_out=100,
        estimated_usd=0.0,
    )

    remote = guard.check_allowed("gemini", estimated_usd=0.0, estimated_tokens=200)
    assert remote.allowed is False
    assert remote.selected_provider == "local_stub"

    local = guard.check_allowed("local_stub", estimated_usd=0.0, estimated_tokens=500)
    assert local.allowed is True


def test_ignores_corrupted_lines_in_usage_log(tmp_path: Path) -> None:
    log_path = tmp_path / "usage.jsonl"
    log_path.write_text("{corrupt\n", encoding="utf-8")
    guard = BudgetGuard(BudgetSettings(), log_path=log_path)
    snap = guard.snapshot()
    assert snap.spent_usd == 0.0
    assert snap.requests_allowed == 0
