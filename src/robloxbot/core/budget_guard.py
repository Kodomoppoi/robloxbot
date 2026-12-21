"""Trava rígida de gastos (FinOps) com log JSONL e fallback automático."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from robloxbot.core.config import BudgetSettings
from robloxbot.core.contracts import UsageRecord

# Provedores considerados locais/sem custo adicional por chamada.
FREE_LOCAL_PROVIDERS = frozenset(
    {"rule", "laya", "gliner", "piper", "kokoro", "ollama", "local_stub", "cache"}
)


class BudgetExceededError(RuntimeError):
    """Lançada quando uma chamada violaria a política de gasto/cota."""


@dataclass(frozen=True)
class BudgetSnapshot:
    """Resumo acumulado do dia UTC atual."""

    day_utc: str
    spent_usd: float
    tokens_used: int
    requests_allowed: int
    requests_blocked: int


@dataclass(frozen=True)
class BudgetDecision:
    """Resultado da validação prévia antes de chamar um provedor."""

    allowed: bool
    selected_provider: str
    reason: str
    projected_usd: float
    projected_tokens: int


class BudgetGuard:
    """Aplica ``daily_usd_cap`` (padrão $0.00), ``daily_token_limit`` e bloqueio de pagos."""

    def __init__(
        self,
        settings: BudgetSettings,
        *,
        fallback_provider: str = "local_stub",
        log_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self.fallback_provider = fallback_provider
        self.log_path = log_path or Path(settings.usage_log_file)

    @staticmethod
    def _today_utc() -> str:
        return datetime.now(UTC).date().isoformat()

    def _read_today_records(self, day_utc: str | None = None) -> list[UsageRecord]:
        target_day = day_utc or self._today_utc()
        if not self.log_path.is_file():
            return []

        records: list[UsageRecord] = []
        for raw_line in self.log_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = UsageRecord.model_validate_json(line)
            except ValueError:
                continue
            if rec.timestamp.astimezone(UTC).date().isoformat() == target_day:
                records.append(rec)
        return records

    def snapshot(self, day_utc: str | None = None) -> BudgetSnapshot:
        target_day = day_utc or self._today_utc()
        records = self._read_today_records(target_day)
        allowed = [r for r in records if not r.blocked]
        blocked = [r for r in records if r.blocked]
        return BudgetSnapshot(
            day_utc=target_day,
            spent_usd=round(sum(r.estimated_usd for r in allowed), 8),
            tokens_used=sum(r.tokens_in + r.tokens_out for r in allowed),
            requests_allowed=len(allowed),
            requests_blocked=len(blocked),
        )

    def check_allowed(
        self,
        provider: str,
        *,
        estimated_usd: float = 0.0,
        estimated_tokens: int = 0,
    ) -> BudgetDecision:
        if estimated_usd < 0 or estimated_tokens < 0:
            raise ValueError("Estimativas de custo e tokens devem ser >= 0.")

        snap = self.snapshot()
        projected_usd = round(snap.spent_usd + estimated_usd, 8)
        projected_tokens = snap.tokens_used + estimated_tokens
        normalized = provider.strip().lower()

        # Bloqueio imediato para custo pago quando allow_paid_providers=False
        if estimated_usd > 0.0 and not self.settings.allow_paid_providers:
            return BudgetDecision(
                allowed=False,
                selected_provider=self.fallback_provider,
                reason="Provedor pago bloqueado (allow_paid_providers=false).",
                projected_usd=projected_usd,
                projected_tokens=projected_tokens,
            )

        # Trava rígida de gasto diário (USD)
        if projected_usd > self.settings.daily_usd_cap:
            return BudgetDecision(
                allowed=False,
                selected_provider=self.fallback_provider,
                reason=(
                    f"Teto diário de USD excedido: "
                    f"${projected_usd:.6f} > ${self.settings.daily_usd_cap:.6f}."
                ),
                projected_usd=projected_usd,
                projected_tokens=projected_tokens,
            )

        # Trava de tokens diários (ignora apenas provedores estritamente locais sem tokens remotos)
        if (
            normalized not in FREE_LOCAL_PROVIDERS
            and estimated_tokens > 0
            and projected_tokens > self.settings.daily_token_limit
        ):
            return BudgetDecision(
                allowed=False,
                selected_provider=self.fallback_provider,
                reason=(
                    f"Limite diário de tokens excedido: "
                    f"{projected_tokens} > {self.settings.daily_token_limit}."
                ),
                projected_usd=projected_usd,
                projected_tokens=projected_tokens,
            )

        return BudgetDecision(
            allowed=True,
            selected_provider=provider,
            reason="Dentro do orçamento.",
            projected_usd=projected_usd,
            projected_tokens=projected_tokens,
        )

    def ensure_allowed(
        self,
        provider: str,
        *,
        estimated_usd: float = 0.0,
        estimated_tokens: int = 0,
    ) -> None:
        """Dispara ``BudgetExceededError`` e registra bloqueio caso viole a política."""
        decision = self.check_allowed(
            provider,
            estimated_usd=estimated_usd,
            estimated_tokens=estimated_tokens,
        )
        if not decision.allowed:
            self.record_usage(
                provider=provider,
                model="blocked",
                tokens_in=estimated_tokens,
                tokens_out=0,
                estimated_usd=estimated_usd,
                blocked=True,
                reason=decision.reason,
            )
            raise BudgetExceededError(decision.reason)

    def record_usage(
        self,
        *,
        provider: str,
        model: str,
        tokens_in: int = 0,
        tokens_out: int = 0,
        estimated_usd: float = 0.0,
        latency_ms: float = 0.0,
        blocked: bool = False,
        reason: str = "",
    ) -> UsageRecord:
        record = UsageRecord(
            provider=provider,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            estimated_usd=estimated_usd,
            latency_ms=latency_ms,
            blocked=blocked,
            reason=reason,
        )
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(record.model_dump(mode="json"), ensure_ascii=False)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(payload + "\n")
        return record
