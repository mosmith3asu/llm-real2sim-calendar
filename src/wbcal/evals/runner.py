"""Run the extractor over eval cases in one or more tier modes (``wbcal eval``).

Modes share requests: the tiered mode's first read is the same request as the fast-only read,
and its escalation is the same request as the strong-only read. With a recording transport each
request is paid for once and then replayed, so comparing all three modes costs little more than
running the fast and strong tiers once each.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from wbcal.budget import BudgetExceededError, BudgetLedger, Purpose, cost_of
from wbcal.evals.cases import EvalCase, EventView
from wbcal.evals.metrics import CaseScore, score_case
from wbcal.extract.base import Extraction, ExtractionError, TierMode
from wbcal.extract.claude import ESTIMATE_USAGE, ClaudeExtractor, ExtractorConfig
from wbcal.extract.image import BoardImage, prepare_image
from wbcal.extract.transport import FixtureMissingError, Transport
from wbcal.log import get_logger
from wbcal.rules import RuleConfig
from wbcal.vision.filters import ImageFilters

log = get_logger(__name__)

MODE_ORDER = (
    TierMode.FAST_ONLY,
    TierMode.STRONG_ONLY,
    TierMode.TIERED,
    TierMode.TIERED_MODEL,
    TierMode.TIERED_EFFORT,
    TierMode.TIERED_REGION,
)
DEFAULT_MODES = (TierMode.FAST_ONLY, TierMode.STRONG_ONLY, TierMode.TIERED)
"""What ``wbcal eval`` runs without ``--mode``. The ``tiered-*`` strategy modes are opt-in:
their escalations are extra requests that need recording first (docs/escalation.md)."""
STRATEGY_MODES = (TierMode.TIERED_MODEL, TierMode.TIERED_EFFORT, TierMode.TIERED_REGION)


@dataclass(frozen=True)
class CaseResult:
    case: EvalCase
    mode: TierMode
    sample: int
    extraction: Extraction | None = None
    error: str | None = None
    score: CaseScore | None = None

    @property
    def predicted(self) -> tuple[EventView, ...]:
        if self.extraction is None:
            return ()
        return tuple(EventView.of_desired(e) for e in self.extraction.rendered.events)

    @property
    def list_cost_usd(self) -> float:
        """What the reads cost at standard (non-batch) prices, replayed or not."""
        if self.extraction is None:
            return 0.0
        return sum(cost_of(a.usage, a.model) for a in self.extraction.attempts)

    @property
    def paid_usd(self) -> float:
        """What this run actually paid (replays are free)."""
        return self.extraction.cost_usd if self.extraction is not None else 0.0

    @property
    def latency_s(self) -> float:
        return self.extraction.latency_s if self.extraction is not None else 0.0


@dataclass
class EvalRun:
    config: ExtractorConfig
    modes: tuple[TierMode, ...]
    cases: tuple[EvalCase, ...]
    repeat: int = 1
    live: bool = False
    started: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    results: list[CaseResult] = field(default_factory=list)
    batch_usd: float = 0.0
    """Paid for batched first reads, whose recordings this run then replays."""

    def for_mode(self, mode: TierMode, sample: int | None = 0) -> list[CaseResult]:
        return [
            r for r in self.results if r.mode is mode and (sample is None or r.sample == sample)
        ]

    @property
    def paid_usd(self) -> float:
        return self.batch_usd + sum(r.paid_usd for r in self.results)


def default_strong_subset(cases: Sequence[EvalCase], every: int = 5) -> set[str]:
    """Real photos plus every ``every``-th synthetic board: the strong-only mode's cases.

    The strong tier costs about 40x the fast one per board, so running it on all synthetic boards
    would eat most of the monthly budget. Tiered escalations can still reach any board.
    """
    synthetic = [c for c in cases if c.kind == "synthetic"]
    return {c.name for c in cases if c.kind != "synthetic"} | {c.name for c in synthetic[::every]}


def run_eval(
    cases: Sequence[EvalCase],
    modes: Sequence[TierMode],
    transport: Transport,
    config: ExtractorConfig,
    rules: RuleConfig,
    *,
    ledger: BudgetLedger | None = None,
    repeat: int = 1,
    strong_cases: set[str] | None = None,
    max_cost_usd: float | None = None,
    live: bool = False,
    run_id: str = "",
    on_result: Callable[[CaseResult], None] | None = None,
    filters: ImageFilters | None = None,
    batch_usd: float = 0.0,
) -> EvalRun:
    """Read every case in every mode ``repeat`` times and score the readings.

    ``filters`` are the image filters applied to every board (``wbcal eval --filters``).
    """
    ordered = tuple(m for m in MODE_ORDER if m in modes)
    run = EvalRun(
        config=config,
        modes=ordered,
        cases=tuple(cases),
        repeat=repeat,
        live=live,
        batch_usd=batch_usd,
    )
    images: dict[str, BoardImage] = {}
    for sample in range(repeat):
        for mode in ordered:
            extractor = ClaudeExtractor(
                transport,
                config,
                rules,
                ledger=ledger,
                purpose=Purpose.EVAL,
                mode=mode,
                run_id=run_id,
                sample=sample,
            )
            model = config.strong.model if mode is TierMode.STRONG_ONLY else config.fast.model
            for case in cases:
                if (
                    mode is TierMode.STRONG_ONLY
                    and strong_cases is not None
                    and case.name not in strong_cases
                ):
                    continue
                if max_cost_usd is not None and (
                    run.paid_usd + cost_of(ESTIMATE_USAGE, model) > max_cost_usd
                ):
                    result = CaseResult(case, mode, sample, error="run cost cap reached")
                else:
                    if case.name not in images:
                        images[case.name] = prepare_image(case.image, filters=filters)
                    result = _run_case(extractor, case, images[case.name], mode, sample)
                run.results.append(result)
                if on_result is not None:
                    on_result(result)
    return run


def _run_case(
    extractor: ClaudeExtractor, case: EvalCase, image: BoardImage, mode: TierMode, sample: int
) -> CaseResult:
    try:
        extraction = extractor.extract(image, case.today)
    except FixtureMissingError as exc:
        return CaseResult(case, mode, sample, error=f"no recording: {exc}")
    except BudgetExceededError as exc:
        return CaseResult(case, mode, sample, error=str(exc))
    except ExtractionError as exc:
        log.warning("eval_case_failed", case=case.name, mode=mode.value, error=str(exc))
        return CaseResult(case, mode, sample, error=str(exc))
    predicted = tuple(EventView.of_desired(e) for e in extraction.rendered.events)
    score = score_case(predicted, case.events, extraction.rendered.window, case.dates)
    return CaseResult(case, mode, sample, extraction=extraction, score=score)
