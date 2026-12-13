"""Choose image filters for the fast tier (``wbcal filters tune``, docs/image-filters.md).

The objective is the one the user sees in the calendar: the number of events the fast tier
(Haiku, never escalated) would create as ``[?] <title>`` or ``[!] Unreadable Event``, summed over
a few photos from this camera. Fewer is better, under guards that stop a filter from "winning"
by hiding writing:

- every photo must still be read (no refusal, no invalid output);
- no more photos may fail the date-alignment check than with no filters;
- the photos must still yield at least ``min_event_ratio`` of the events read with no filters.

The search is greedy, one filter at a time (coordinate descent), starting from "all off": each
step tries the next setting on top of the best so far and keeps it only if it removes at least
``min_gain`` tags (ties go to more events, then to fewer filters). Passes repeat until a pass
changes nothing, no tagged events are left, or the query budget runs out. The budget is a hard
cap on Claude calls, enforced by :class:`QueryCapTransport`, so the user's number is never
exceeded.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from wbcal.budget import LedgerEntry, TokenUsage, cost_of
from wbcal.extract.base import ExtractionError, TierMode
from wbcal.extract.claude import ESTIMATE_USAGE, ClaudeExtractor
from wbcal.extract.image import prepare_image
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.transport import Transport, TransportResult
from wbcal.log import get_logger
from wbcal.rules import Tag
from wbcal.vision.board import Corners
from wbcal.vision.filters import ImageFilters
from wbcal.vision.frames import ImageArray

log = get_logger(__name__)

SEARCH_SPACE: tuple[tuple[str, tuple[Any, ...]], ...] = (
    ("flatten_background", (4.0, 8.0)),
    ("white_balance", (True,)),
    ("clahe", (1.5, 3.0)),
    ("sharpen", (0.6, 1.2)),
    ("gamma", (1.4,)),
    ("saturation", (1.5,)),
    ("denoise", (30,)),
)
"""Filters in the order they are tried, with the settings tried for each. Lighting problems
(glare, gradients, colour cast) come first because they are the most common on a whiteboard."""


def candidates_per_pass() -> int:
    """Filter settings tried in one full pass (the no-filter baseline not included)."""
    return sum(len(values) for _, values in SEARCH_SPACE)


# ---------------------------------------------------------------- cost estimate


@dataclass(frozen=True)
class CostEstimate:
    usd_per_query: float
    source: str
    """Where the number came from, shown to the user."""


def estimate_query_cost(
    model: str,
    *,
    ledger_entries: Iterable[LedgerEntry] = (),
    fixtures: Path | None = None,
) -> CostEstimate:
    """Estimated dollars for one fast-tier read, at standard (non-batch) prices.

    In order of preference: the average of this machine's past calls to ``model`` (the budget
    ledger, real photos from this camera), the average of the recorded eval reads for ``model``,
    or a fixed token estimate.
    """
    usages = [
        TokenUsage(e.input_tokens, e.output_tokens, e.cache_write_tokens, e.cache_read_tokens)
        for e in ledger_entries
        if e.model == model
    ]
    if usages:
        cost = statistics.fmean(cost_of(u, model) for u in usages)
        return CostEstimate(
            cost, f"from the average of {len(usages)} earlier calls on this machine"
        )
    recorded = _recorded_usages(fixtures, model) if fixtures is not None else []
    if recorded:
        cost = statistics.fmean(cost_of(u, model) for u in recorded)
        return CostEstimate(cost, f"from the average of {len(recorded)} recorded eval reads")
    return CostEstimate(
        cost_of(ESTIMATE_USAGE, model), "a rough token estimate (no earlier calls to go on)"
    )


def _recorded_usages(root: Path, model: str) -> list[TokenUsage]:
    usages: list[TokenUsage] = []
    if not root.is_dir():
        return usages
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["request"]["model"] != model:
                continue
            usage = data["response"]["usage"]
            usages.append(
                TokenUsage(
                    input_tokens=int(usage["input_tokens"]),
                    output_tokens=int(usage["output_tokens"]),
                    cache_write_tokens=int(usage.get("cache_creation_input_tokens") or 0),
                    cache_read_tokens=int(usage.get("cache_read_input_tokens") or 0),
                )
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return usages


# ---------------------------------------------------------------- the query cap


class QueryBudgetSpentError(ExtractionError):
    """The tuning run's query cap is reached; this call was not made."""


class QueryCapTransport:
    """Passes at most ``max_queries`` requests to ``inner`` and refuses the rest."""

    def __init__(self, inner: Transport, max_queries: int) -> None:
        self.inner = inner
        self.max_queries = max_queries
        self.used = 0
        self.refused = 0

    @property
    def remaining(self) -> int:
        return max(0, self.max_queries - self.used)

    def send(self, request: ClaudeRequest) -> TransportResult:
        if self.used >= self.max_queries:
            self.refused += 1
            msg = f"the tuning budget of {self.max_queries} Claude queries is used up"
            raise QueryBudgetSpentError(msg)
        self.used += 1
        return self.inner.send(request)


# ---------------------------------------------------------------- reading photos


@dataclass(frozen=True)
class TuningPhoto:
    name: str
    image: ImageArray
    today: dt.date


@dataclass(frozen=True)
class PhotoRead:
    """One photo read by the fast tier with one filter setting."""

    photo: str
    tagged: int = 0
    events: int = 0
    alignment_ok: bool = True
    cost_usd: float = 0.0
    error: str | None = None


class PhotoReader(Protocol):
    @property
    def remaining(self) -> int:
        """Claude queries left in the budget."""
        ...

    @property
    def refusals(self) -> int:
        """Calls refused so far because the budget was used up."""
        ...

    def read(self, photo: TuningPhoto, filters: ImageFilters) -> PhotoRead: ...


class FastTierReader:
    """Reads photos with the real extractor in fast-only mode (never escalates)."""

    def __init__(
        self,
        extractor: ClaudeExtractor,
        cap: QueryCapTransport,
        *,
        crop: tuple[int, int, int, int] | None = None,
        corners: Corners | None = None,
        find_board: bool = True,
    ) -> None:
        if extractor.mode is not TierMode.FAST_ONLY:
            msg = "filter tuning reads with the fast tier only (TierMode.FAST_ONLY)"
            raise ValueError(msg)
        self.extractor = extractor
        self.cap = cap
        self.crop = crop
        self.corners = corners
        self.find_board = find_board

    @property
    def remaining(self) -> int:
        return self.cap.remaining

    @property
    def refusals(self) -> int:
        return self.cap.refused

    def read(self, photo: TuningPhoto, filters: ImageFilters) -> PhotoRead:
        image = prepare_image(
            photo.image,
            crop=self.crop,
            corners=self.corners,
            find_board=self.find_board,
            filters=filters,
        )
        try:
            extraction = self.extractor.extract(image, photo.today)
        except ExtractionError as exc:
            cost = sum(a.cost_usd for a in exc.attempts)
            return PhotoRead(photo.name, cost_usd=cost, error=str(exc))
        rendered = extraction.rendered
        tagged = sum(1 for e in rendered.events if e.tag is not Tag.CLEAR)
        return PhotoRead(
            photo.name,
            tagged=tagged,
            events=len(rendered.events),
            alignment_ok=extraction.alignment.ok,
            cost_usd=extraction.cost_usd,
        )


# ---------------------------------------------------------------- the search


@dataclass(frozen=True)
class CandidateResult:
    filters: ImageFilters
    reads: tuple[PhotoRead, ...]
    complete: bool = True
    """False if the query budget ran out part-way; such a result is never chosen."""

    @property
    def tagged(self) -> int:
        return sum(r.tagged for r in self.reads)

    @property
    def events(self) -> int:
        return sum(r.events for r in self.reads)

    @property
    def errors(self) -> int:
        return sum(1 for r in self.reads if r.error is not None)

    @property
    def misaligned(self) -> int:
        return sum(1 for r in self.reads if r.error is None and not r.alignment_ok)

    @property
    def cost_usd(self) -> float:
        return sum(r.cost_usd for r in self.reads)


@dataclass
class TuningResult:
    baseline: CandidateResult | None
    best: CandidateResult | None
    tried: list[CandidateResult] = field(default_factory=list)
    queries_used: int = 0
    stopped_because: str = ""

    @property
    def chosen(self) -> ImageFilters:
        """The filters to save: the best eligible setting, or all off."""
        return self.best.filters if self.best is not None else ImageFilters()

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.tried)

    def summary(self) -> dict[str, Any]:
        """What goes into the saved file's ``tuning`` section."""
        return {
            "objective": "fewest fast-tier events tagged [?] or [!]",
            "baseline_tagged": self.baseline.tagged if self.baseline else None,
            "baseline_events": self.baseline.events if self.baseline else None,
            "best_tagged": self.best.tagged if self.best else None,
            "best_events": self.best.events if self.best else None,
            "candidates_tried": len(self.tried),
            "queries_used": self.queries_used,
            "cost_usd": round(self.cost_usd, 6),
            "stopped_because": self.stopped_because,
            "tried": [
                {
                    "filters": c.filters.active(),
                    "tagged": c.tagged,
                    "events": c.events,
                    "errors": c.errors,
                    "misaligned": c.misaligned,
                    "complete": c.complete,
                }
                for c in self.tried
            ],
        }


@dataclass(frozen=True)
class TuningOptions:
    min_event_ratio: float = 0.9
    """A setting must keep this share of the baseline's events (it must not hide writing)."""
    min_gain: int = 1
    """Tags a setting must remove to replace the current best (reads are a little noisy)."""
    max_passes: int = 3


def eligible(candidate: CandidateResult, baseline: CandidateResult, options: TuningOptions) -> bool:
    """Whether ``candidate`` may be chosen at all (see the module docstring)."""
    if not candidate.complete or candidate.errors:
        return False
    if candidate.misaligned > baseline.misaligned:
        return False
    return candidate.events >= math.ceil(options.min_event_ratio * baseline.events)


def better(candidate: CandidateResult, current: CandidateResult, options: TuningOptions) -> bool:
    """Whether ``candidate`` should replace ``current`` as the best setting."""
    gain = current.tagged - candidate.tagged
    if gain >= options.min_gain:
        return True
    if gain < 0 or candidate.tagged != current.tagged:
        return False
    if candidate.events != current.events:
        return candidate.events > current.events
    return len(candidate.filters.active()) < len(current.filters.active())


ProgressHook = Callable[[CandidateResult], None]


def tune_filters(
    photos: Sequence[TuningPhoto],
    reader: PhotoReader,
    options: TuningOptions | None = None,
    *,
    on_candidate: ProgressHook | None = None,
    queries_used: Callable[[], int] | None = None,
) -> TuningResult:
    """Search for the filter settings with the fewest fast-tier tags (see the module docstring)."""
    options = options or TuningOptions()
    if not photos:
        msg = "filter tuning needs at least one photo"
        raise ValueError(msg)
    start_remaining = reader.remaining
    seen: dict[ImageFilters, CandidateResult] = {}
    result = TuningResult(baseline=None, best=None)

    def evaluate(filters: ImageFilters) -> CandidateResult | None:
        if filters in seen:
            return seen[filters]
        if reader.remaining < len(photos):
            return None
        mark = reader.refusals
        reads = tuple(reader.read(photo, filters) for photo in photos)
        candidate = CandidateResult(filters, reads, complete=reader.refusals == mark)
        seen[filters] = candidate
        result.tried.append(candidate)
        log.info(
            "filter_candidate",
            filters=filters.describe(),
            tagged=candidate.tagged,
            events=candidate.events,
            errors=candidate.errors,
            complete=candidate.complete,
        )
        if on_candidate is not None:
            on_candidate(candidate)
        return candidate

    def finish(reason: str) -> TuningResult:
        result.stopped_because = reason
        result.queries_used = (
            queries_used() if queries_used is not None else start_remaining - reader.remaining
        )
        return result

    baseline = evaluate(ImageFilters())
    if baseline is None:
        return finish(f"the budget is smaller than one read per photo ({len(photos)})")
    result.baseline = baseline
    if not baseline.complete or baseline.errors:
        return finish("the photos could not all be read without filters; fix that first")
    result.best = baseline
    for _ in range(options.max_passes):
        improved = False
        for name, values in SEARCH_SPACE:
            for value in values:
                filters = result.best.filters.model_copy(update={name: value})
                candidate = evaluate(filters)
                if candidate is None:
                    return finish("the query budget ran out")
                if eligible(candidate, baseline, options) and better(
                    candidate, result.best, options
                ):
                    result.best = candidate
                    improved = True
                if result.best.tagged == 0:
                    return finish("no tagged events are left")
        if not improved:
            return finish("a full pass found nothing better")
    return finish(f"reached {options.max_passes} passes")
