"""Cost accounting and call limits for the Claude API (spec C3, C4).

Cost is computed from each response's ``usage`` and the pricing table below, never estimated
after the fact. Every call is appended to a small JSON-lines ledger so the monthly spend survives
restarts. The ledger is the only thing the budget check reads.

Prices are US dollars per million tokens, first-party Claude API, standard (non-batch) rates.
Message Batches bill at half price; :func:`cost_of` takes ``batch=True`` for those. Keep the
table in step with https://platform.claude.com/docs/en/about-claude/pricing when prices change.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from wbcal.log import get_logger

log = get_logger(__name__)

PRICES_CHECKED = dt.date(2026, 12, 7)


@dataclass(frozen=True)
class ModelPrice:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_write: float
    """5-minute cache writes (1.25x input)."""
    cache_read: float


PRICING: dict[str, ModelPrice] = {
    "claude-haiku-5-5": ModelPrice(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01),
    "claude-sonnet-5-5": ModelPrice(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
    "claude-opus-5-5": ModelPrice(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
    "claude-opus-5-6": ModelPrice(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
}


class UsageLike(Protocol):
    """The fields of ``anthropic.types.Usage`` that cost depends on."""

    @property
    def input_tokens(self) -> int: ...
    @property
    def output_tokens(self) -> int: ...
    @property
    def cache_creation_input_tokens(self) -> int | None: ...
    @property
    def cache_read_input_tokens(self) -> int | None: ...


@dataclass(frozen=True)
class TokenUsage:
    """Token counts for one call, copied out of the SDK's ``Usage``."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    @classmethod
    def of(cls, usage: UsageLike) -> TokenUsage:
        return cls(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
        )

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
        )


class UnknownModelPriceError(KeyError):
    """The model has no entry in :data:`PRICING`, so its cost cannot be tracked."""


def price_of(model: str) -> ModelPrice:
    try:
        return PRICING[model]
    except KeyError:
        msg = f"no price for model {model!r}; add it to wbcal.budget.PRICING"
        raise UnknownModelPriceError(msg) from None


def cost_of(usage: TokenUsage, model: str, *, batch: bool = False) -> float:
    """Dollar cost of one call."""
    price = price_of(model)
    dollars = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_write_tokens * price.cache_write
        + usage.cache_read_tokens * price.cache_read
    ) / 1_000_000
    return dollars / 2 if batch else dollars


class Purpose(StrEnum):
    """Why a call was made. Every purpose counts toward the monthly budget."""

    LIVE = "live"
    EVAL = "eval"
    MANUAL = "manual"
    TUNE = "tune"
    """``wbcal filters tune``: reads spent choosing image filters."""


@dataclass(frozen=True)
class LedgerEntry:
    at: dt.datetime
    model: str
    purpose: Purpose
    cost_usd: float
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int
    run_id: str = ""

    def to_json(self) -> str:
        data = asdict(self)
        data["at"] = self.at.isoformat()
        return json.dumps(data, sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> LedgerEntry:
        data = json.loads(line)
        data["at"] = dt.datetime.fromisoformat(data["at"])
        data["purpose"] = Purpose(data["purpose"])
        return cls(**data)


class BudgetExceededError(RuntimeError):
    """The monthly budget is spent (spec C4). No calls until next month."""


class CallLimitError(RuntimeError):
    """Too soon since the last call, or too many calls today (spec C3)."""


@dataclass(frozen=True)
class Limits:
    monthly_budget_usd: float
    min_seconds_between_calls: int = 0
    max_calls_per_day: int = 0
    """0 means no daily limit."""


class BudgetLedger:
    """Append-only record of Claude calls, with the budget and rate checks."""

    def __init__(self, path: Path | None, limits: Limits) -> None:
        """``path=None`` keeps the ledger in memory only (tests, dry runs)."""
        self.path = path
        self.limits = limits
        self._entries: list[LedgerEntry] = []
        if path is not None and path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
            self._entries = [LedgerEntry.from_json(line) for line in lines if line.strip()]

    @property
    def entries(self) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries)

    def month_spend(self, now: dt.datetime) -> float:
        """Dollars spent in ``now``'s calendar month (in ``now``'s timezone)."""
        return sum(
            e.cost_usd
            for e in self._entries
            if (local := e.at.astimezone(now.tzinfo)).year == now.year and local.month == now.month
        )

    def remaining(self, now: dt.datetime) -> float:
        return max(0.0, self.limits.monthly_budget_usd - self.month_spend(now))

    def calls_today(self, now: dt.datetime, purpose: Purpose = Purpose.LIVE) -> int:
        today = now.date()
        return sum(
            1
            for e in self._entries
            if e.purpose is purpose and e.at.astimezone(now.tzinfo).date() == today
        )

    def check(
        self,
        now: dt.datetime,
        purpose: Purpose,
        *,
        estimate_usd: float = 0.0,
        pacing: bool = True,
    ) -> None:
        """Raise if a call made now would break a limit.

        The budget applies to every purpose. The pacing limits (C3) only apply to the live loop,
        so an eval run is not throttled, but it still cannot spend past the monthly cap.

        ``pacing=False`` checks the budget only. The extractor uses it for the calls inside one
        reading (the alignment re-ask and the strong-tier re-read, M2): those follow the first
        call within seconds, so a per-call gap would block every escalation. The live loop
        paces whole readings with :meth:`check_pacing` instead.
        """
        spent = self.month_spend(now)
        if spent + estimate_usd > self.limits.monthly_budget_usd:
            msg = (
                f"monthly budget ${self.limits.monthly_budget_usd:.2f} reached "
                f"(spent ${spent:.4f}, this call needs about ${estimate_usd:.4f})"
            )
            raise BudgetExceededError(msg)
        if purpose is Purpose.LIVE and pacing:
            self.check_pacing(now)

    def check_pacing(self, now: dt.datetime) -> None:
        """Raise :class:`CallLimitError` if starting a live reading now would break C3."""
        live = [e for e in self._entries if e.purpose is Purpose.LIVE]
        if live and self.limits.min_seconds_between_calls:
            since = (now - max(e.at for e in live)).total_seconds()
            if since < self.limits.min_seconds_between_calls:
                msg = (
                    f"last call was {since:.0f}s ago; the minimum gap is "
                    f"{self.limits.min_seconds_between_calls}s"
                )
                raise CallLimitError(msg)
        if self.limits.max_calls_per_day and (
            self.calls_today(now) >= self.limits.max_calls_per_day
        ):
            msg = f"daily limit of {self.limits.max_calls_per_day} calls reached"
            raise CallLimitError(msg)

    def record(self, entry: LedgerEntry) -> None:
        self._entries.append(entry)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(entry.to_json() + "\n")
        log.info(
            "claude_call_cost",
            model=entry.model,
            purpose=entry.purpose.value,
            cost_usd=round(entry.cost_usd, 6),
            input_tokens=entry.input_tokens,
            output_tokens=entry.output_tokens,
            cache_write_tokens=entry.cache_write_tokens,
            cache_read_tokens=entry.cache_read_tokens,
        )
