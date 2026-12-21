"""Cost from usage, the monthly budget and the live-loop pacing limits (spec C3, C4)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from wbcal.budget import (
    BudgetExceededError,
    BudgetLedger,
    CallLimitError,
    LedgerEntry,
    Limits,
    Purpose,
    TokenUsage,
    UnknownModelPriceError,
    cost_of,
)

UTC = dt.UTC
NOW = dt.datetime(2026, 12, 7, 12, tzinfo=UTC)


def entry(at: dt.datetime, cost: float, purpose: Purpose = Purpose.LIVE) -> LedgerEntry:
    return LedgerEntry(at, "claude-haiku-5-5", purpose, cost, 1, 1, 0, 0)


def test_cost_counts_every_token_kind() -> None:
    usage = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_write_tokens=1_000_000,
        cache_read_tokens=1_000_000,
    )
    assert cost_of(usage, "claude-opus-5-5") == pytest.approx(4 + 20 + 5 + 0.2)
    assert cost_of(usage, "claude-opus-5-5", batch=True) == pytest.approx((4 + 20 + 5 + 0.2) / 2)
    assert cost_of(usage, "claude-opus-5-6") == pytest.approx(4 + 20 + 5 + 0.2)


def test_unknown_model_has_no_silent_price() -> None:
    with pytest.raises(UnknownModelPriceError):
        cost_of(TokenUsage(1, 1), "claude-made-up")


def test_month_spend_only_counts_this_month() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=10))
    ledger.record(entry(dt.datetime(2026, 11, 30, 23, tzinfo=UTC), 5.0))
    ledger.record(entry(dt.datetime(2026, 12, 1, 1, tzinfo=UTC), 1.5))
    ledger.record(entry(NOW, 0.25, Purpose.EVAL))
    assert ledger.month_spend(NOW) == pytest.approx(1.75)
    assert ledger.remaining(NOW) == pytest.approx(8.25)


def test_budget_applies_to_every_purpose() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=1.0))
    ledger.record(entry(NOW, 0.95, Purpose.EVAL))
    for purpose in Purpose:
        with pytest.raises(BudgetExceededError):
            ledger.check(NOW, purpose, estimate_usd=0.1)
    ledger.check(NOW, Purpose.EVAL, estimate_usd=0.01)


def test_pacing_limits_only_apply_to_the_live_loop() -> None:
    ledger = BudgetLedger(
        None, Limits(monthly_budget_usd=10, min_seconds_between_calls=120, max_calls_per_day=2)
    )
    ledger.record(entry(NOW - dt.timedelta(seconds=30), 0.01))
    with pytest.raises(CallLimitError, match="minimum gap"):
        ledger.check(NOW, Purpose.LIVE)
    ledger.check(NOW, Purpose.EVAL)
    ledger.record(entry(NOW - dt.timedelta(seconds=10), 0.01, Purpose.EVAL))
    ledger.check(NOW + dt.timedelta(minutes=5), Purpose.LIVE)
    ledger.record(entry(NOW - dt.timedelta(seconds=5), 0.01))
    with pytest.raises(CallLimitError, match="daily limit"):
        ledger.check(NOW + dt.timedelta(minutes=5), Purpose.LIVE)


def test_ledger_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "state" / "usage.jsonl"
    first = BudgetLedger(path, Limits(monthly_budget_usd=10))
    first.record(entry(NOW, 0.5))
    first.record(entry(NOW, 0.25, Purpose.EVAL))
    again = BudgetLedger(path, Limits(monthly_budget_usd=10))
    assert again.entries == first.entries
    assert again.month_spend(NOW) == pytest.approx(0.75)


def test_budget_only_checks_skip_pacing_and_check_pacing_does_it_alone() -> None:
    ledger = BudgetLedger(
        None, Limits(monthly_budget_usd=1, min_seconds_between_calls=120, max_calls_per_day=1)
    )
    ledger.record(entry(NOW - dt.timedelta(seconds=5), 0.5))
    ledger.check(NOW, Purpose.LIVE, pacing=False)
    with pytest.raises(CallLimitError, match="minimum gap"):
        ledger.check_pacing(NOW)
    with pytest.raises(CallLimitError, match="daily limit"):
        ledger.check_pacing(NOW + dt.timedelta(minutes=5))
    with pytest.raises(BudgetExceededError):
        ledger.check(NOW, Purpose.LIVE, estimate_usd=0.6, pacing=False)
