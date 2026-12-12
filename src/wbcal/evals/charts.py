"""Charts that compare escalation strategies (``wbcal eval --plots``, ``wbcal plot-cost``).

Drawn with OpenCV, like the detector chart, so no plotting library is needed. Each mode or
strategy keeps one colour in every chart (and the region colour matches ``wbcal overlay
--region``), so the charts read as one set in the demo video (docs/escalation.md).

- :func:`plot_frontier`: cost per board (log scale) against F1, one point per mode, with the
  cost-accuracy frontier through the points no other mode beats on both.
- :func:`plot_escalations`: one dot per escalated board, coloured by whether the escalation
  made it better, the same or worse, one row per tiered mode.
- :func:`plot_cost_breakdown`: what one read (or escalation) cost, split into cache reads,
  cache writes, uncached input and output tokens, in dollars.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from wbcal.budget import TokenUsage, price_of
from wbcal.evals.cases import EventView
from wbcal.evals.metrics import CaseScore, Totals, score_case
from wbcal.evals.runner import CaseResult, EvalRun
from wbcal.extract.base import Tier, TierMode
from wbcal.vision.frames import ImageArray

Colour = tuple[int, int, int]  # BGR

INK: Colour = (40, 40, 40)
PAPER: Colour = (255, 255, 255)
FAINT: Colour = (225, 225, 225)
BETTER: Colour = (60, 160, 60)
SAME: Colour = (170, 170, 170)
WORSE: Colour = (50, 50, 210)

MODE_COLOURS: dict[TierMode, Colour] = {
    TierMode.FAST_ONLY: (150, 150, 150),
    TierMode.STRONG_ONLY: (70, 70, 70),
    TierMode.TIERED: (200, 120, 40),
    TierMode.TIERED_MODEL: (200, 120, 40),
    TierMode.TIERED_EFFORT: (30, 140, 240),
    TierMode.TIERED_REGION: (180, 60, 200),
}
"""Fast grey, strong dark grey, model blue, effort orange, region magenta."""

TIER_COLOURS: dict[str, Colour] = {
    Tier.FAST.value: MODE_COLOURS[TierMode.FAST_ONLY],
    Tier.STRONG.value: MODE_COLOURS[TierMode.TIERED_MODEL],
    Tier.BOOSTED.value: MODE_COLOURS[TierMode.TIERED_EFFORT],
    Tier.REGION.value: MODE_COLOURS[TierMode.TIERED_REGION],
}

PART_COLOURS: dict[str, Colour] = {
    "cache read": (215, 200, 170),
    "cache write": (180, 150, 100),
    "input": (120, 90, 40),
    "output": (40, 110, 230),
}

MODE_NAMES: dict[TierMode, str] = {
    TierMode.FAST_ONLY: "fast only",
    TierMode.STRONG_ONLY: "strong only",
    TierMode.TIERED: "two-tier",
    TierMode.TIERED_MODEL: "model escalation",
    TierMode.TIERED_EFFORT: "effort escalation",
    TierMode.TIERED_REGION: "region escalation",
}

_FONT = cv2.FONT_HERSHEY_SIMPLEX


@dataclass(frozen=True)
class Point:
    label: str
    cost: float
    f1: float
    colour: Colour


@dataclass(frozen=True)
class EscalationRow:
    label: str
    outcomes: tuple[int, ...]
    """Per escalated board: 1 better, 0 same, -1 worse (false positives + negatives)."""
    extra_cost: float
    """Mean cost of the calls after the fast read, per escalated board."""
    colour: Colour


@dataclass(frozen=True)
class CostBar:
    label: str
    parts: dict[str, float]
    """Dollars per part: ``cache read``, ``cache write``, ``input``, ``output``."""

    @property
    def total(self) -> float:
        return sum(self.parts.values())


# ---------------------------------------------------------------------------- data


def cost_parts(usage: TokenUsage, model: str) -> dict[str, float]:
    """A call's cost at standard prices, split by kind of token."""
    price = price_of(model)
    return {
        "cache read": usage.cache_read_tokens * price.cache_read / 1e6,
        "cache write": usage.cache_write_tokens * price.cache_write / 1e6,
        "input": usage.input_tokens * price.input / 1e6,
        "output": usage.output_tokens * price.output / 1e6,
    }


def _add(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    return {k: a.get(k, 0.0) + b.get(k, 0.0) for k in PART_COLOURS}


def frontier_points(run: EvalRun) -> list[Point]:
    """One point per mode: mean cost per board at standard prices against event F1."""
    points = []
    for mode in run.modes:
        results = [r for r in run.for_mode(mode) if r.score is not None]
        if not results:
            continue
        totals = Totals()
        for score in (r.score for r in results):
            if score is not None:
                totals.add(score)
        cost = sum(r.list_cost_usd for r in results) / len(results)
        points.append(Point(MODE_NAMES[mode], cost, totals.f1, MODE_COLOURS[mode]))
    return points


def _fast_score(result: CaseResult) -> CaseScore | None:
    extraction = result.extraction
    if extraction is None or extraction.fast_rendered is None:
        return None
    fast = extraction.fast_rendered
    predicted = tuple(EventView.of_desired(e) for e in fast.events)
    return score_case(predicted, result.case.events, fast.window, result.case.dates)


def escalation_rows(run: EvalRun) -> list[EscalationRow]:
    """For each tiered mode, how each escalated board changed, and the escalation's cost."""
    rows = []
    for mode in run.modes:
        if not mode.is_tiered:
            continue
        outcomes: list[int] = []
        cost = 0.0
        for r in run.for_mode(mode):
            before = _fast_score(r)
            if before is None or r.score is None or r.extraction is None:
                continue
            delta = (before.false_positives + before.false_negatives) - (
                r.score.false_positives + r.score.false_negatives
            )
            outcomes.append((delta > 0) - (delta < 0))
            cost += sum(
                sum(cost_parts(a.usage, a.model).values())
                for a in r.extraction.attempts
                if a.tier is not Tier.FAST
            )
        mean = cost / len(outcomes) if outcomes else 0.0
        rows.append(EscalationRow(MODE_NAMES[mode], tuple(outcomes), mean, MODE_COLOURS[mode]))
    return rows


def escalation_cost_bars(run: EvalRun) -> list[CostBar]:
    """The mean cost of one escalation per tiered mode, split by kind of token."""
    bars = []
    for mode in run.modes:
        if not mode.is_tiered:
            continue
        total: dict[str, float] = {}
        n = 0
        for r in run.for_mode(mode):
            if r.extraction is None or r.extraction.fast_rendered is None:
                continue
            n += 1
            for a in r.extraction.attempts:
                if a.tier is not Tier.FAST:
                    total = _add(total, cost_parts(a.usage, a.model))
        if n:
            bars.append(CostBar(MODE_NAMES[mode], {k: v / n for k, v in total.items()}))
    return bars


def trace_cost_bar(label: str, calls: Sequence[dict[str, object]]) -> CostBar:
    """A reading trace's calls (``ReadingTrace.calls``) as one cost bar."""
    total: dict[str, float] = {}
    for call in calls:
        usage = TokenUsage(
            input_tokens=int(str(call["input_tokens"])),
            output_tokens=int(str(call["output_tokens"])),
            cache_write_tokens=int(str(call["cache_write_tokens"])),
            cache_read_tokens=int(str(call["cache_read_tokens"])),
        )
        total = _add(total, cost_parts(usage, str(call["model"])))
    return CostBar(label, total)


# ---------------------------------------------------------------------------- drawing


def _canvas(size: tuple[int, int]) -> ImageArray:
    return np.full((size[1], size[0], 3), 255, dtype=np.uint8)


def _text(
    img: ImageArray, text: str, org: tuple[int, int], scale: float = 0.6, colour: Colour = INK
) -> None:
    cv2.putText(img, text, org, _FONT, scale, colour, max(1, round(scale * 2)), cv2.LINE_AA)


def _money(value: float) -> str:
    return f"${value:.4f}" if value < 0.1 else f"${value:.3f}"


def _label_box(
    label: str,
    point: tuple[int, int],
    placed: Sequence[tuple[int, int, int, int]],
    *,
    bounds: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Where a point's label goes: right of it, or left near the right edge, below any overlap."""
    (w, h), _ = cv2.getTextSize(label, _FONT, 0.55, 1)
    x, y = point
    x0 = x + 18 if x + 18 + w <= bounds[2] - 6 else x - 18 - w
    x0 = max(bounds[0] + 6, x0)
    y1 = max(bounds[1] + h + 6, y - 14)
    for _ in range(len(placed) + 1):
        box = (x0, y1 - h, x0 + w, y1)
        hit = [b for b in placed if box[0] < b[2] + 8 and b[0] < box[2] + 8
               and box[1] < b[3] + 8 and b[1] < box[3] + 8]  # fmt: skip
        if not hit:
            break
        y1 = max(b[3] for b in hit) + h + 12
    return x0, y1 - h, x0 + w, y1


def plot_frontier(
    points: Sequence[Point], *, title: str = "", size: tuple[int, int] = (1600, 900)
) -> ImageArray:
    """Cost per board (log scale) against F1, with the frontier of non-dominated points."""
    img = _canvas(size)
    width, height = size
    left, right, top, bottom = 110, 60, 90, 90
    pw, ph = width - left - right, height - top - bottom
    _text(img, title or "Accuracy vs cost per board", (left, 45), 0.9)
    usable = [p for p in points if p.cost > 0]
    if not usable:
        _text(img, "no scored boards", (left, top + 40))
        return img
    lo = 10 ** math.floor(math.log10(min(p.cost for p in usable)))
    hi = 10 ** math.ceil(math.log10(max(p.cost for p in usable)))
    hi = max(hi, lo * 10)
    f_lo = max(0.0, math.floor(min(p.f1 for p in usable) * 200 - 1) / 200)
    f_hi = min(1.0, math.ceil(max(p.f1 for p in usable) * 200 + 1) / 200)
    f_hi = max(f_hi, f_lo + 0.01)

    def xy(cost: float, f1: float) -> tuple[int, int]:
        x = left + (math.log10(cost) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)) * pw
        y = top + ph - (f1 - f_lo) / (f_hi - f_lo) * ph
        return round(x), round(y)

    cv2.rectangle(img, (left, top), (left + pw, top + ph), FAINT, 1)
    decade = lo
    while decade <= hi * 1.0001:
        x, _ = xy(decade, f_lo)
        cv2.line(img, (x, top), (x, top + ph), FAINT, 1)
        _text(img, _money(decade), (x - 30, top + ph + 28), 0.5)
        decade *= 10
    steps = 5
    for i in range(steps + 1):
        f1 = f_lo + (f_hi - f_lo) * i / steps
        _, y = xy(lo, f1)
        cv2.line(img, (left, y), (left + pw, y), FAINT, 1)
        _text(img, f"{f1:.3f}", (20, y + 6), 0.5)
    _text(img, "cost per board, standard prices (log scale)", (left + pw // 2 - 220, height - 25))
    _text(img, "event F1", (20, top - 20), 0.6)

    frontier = sorted(usable, key=lambda p: (p.cost, -p.f1))
    best: list[Point] = []
    for p in frontier:
        if not best or p.f1 > best[-1].f1:
            best.append(p)
    if len(best) > 1:
        pts = np.array([xy(p.cost, p.f1) for p in best], dtype=np.int32)
        cv2.polylines(img, [pts], False, (160, 160, 160), 2, cv2.LINE_AA)
    dots = [(p, xy(p.cost, p.f1)) for p in usable]
    placed: list[tuple[int, int, int, int]] = [
        (x - 12, y - 12, x + 12, y + 12) for _, (x, y) in dots
    ]
    for p, (x, y) in sorted(dots, key=lambda d: (d[0].cost, d[0].label)):
        label = f"{p.label}  F1 {p.f1:.3f}, {_money(p.cost)}"
        box = _label_box(label, (x, y), placed, bounds=(left, top, left + pw, top + ph))
        placed.append(box)
        cv2.rectangle(img, (box[0] - 4, box[1] - 4), (box[2] + 4, box[3] + 4), PAPER, -1)
        _text(img, label, (box[0], box[3]), 0.55, p.colour)
    for p, (x, y) in dots:
        cv2.circle(img, (x, y), 11, p.colour, -1, cv2.LINE_AA)
        cv2.circle(img, (x, y), 11, PAPER, 2, cv2.LINE_AA)
    _text(img, "grey line: frontier (no other mode is both cheaper and more accurate)",
          (left, top - 15), 0.5, (120, 120, 120))  # fmt: skip
    return img


def plot_escalations(
    rows: Sequence[EscalationRow], *, title: str = "", size: tuple[int, int] = (1600, 500)
) -> ImageArray:
    """One row per tiered mode; one dot per escalated board, coloured by its outcome."""
    height = max(size[1], 170 + 90 * len(rows))
    img = _canvas((size[0], height))
    left, right = 330, 330
    _text(img, title or "What each escalation did to the boards it touched", (30, 45), 0.9)
    x = 30
    for name, colour in (("better", BETTER), ("same", SAME), ("worse", WORSE)):
        cv2.circle(img, (x + 8, 80), 8, colour, -1, cv2.LINE_AA)
        _text(img, name, (x + 22, 86), 0.55)
        x += 130
    _text(img, "extra cost per escalation", (size[0] - right + 30, 86), 0.55)
    if not rows:
        _text(img, "no tiered modes in this run", (30, 140))
        return img
    span = size[0] - left - right
    for i, row in enumerate(rows):
        y = 150 + 90 * i
        _text(img, row.label, (30, y + 7), 0.65, row.colour)
        cv2.line(img, (left, y), (left + span, y), FAINT, 1)
        if not row.outcomes:
            _text(img, "no escalations", (left, y + 7), 0.55, (150, 150, 150))
        step = min(36, span / max(len(row.outcomes), 1))
        for j, outcome in enumerate(sorted(row.outcomes, reverse=True)):
            colour = BETTER if outcome > 0 else WORSE if outcome < 0 else SAME
            cv2.circle(img, (round(left + 14 + j * step), y), 12, colour, -1, cv2.LINE_AA)
        n = len(row.outcomes)
        better = sum(o > 0 for o in row.outcomes)
        worse = sum(o < 0 for o in row.outcomes)
        summary = f"{_money(row.extra_cost)}  ({better} better, {worse} worse of {n})"
        _text(img, summary, (size[0] - right + 30, y + 7), 0.55)
    return img


def plot_cost_breakdown(
    bars: Sequence[CostBar], *, title: str = "", size: tuple[int, int] = (1600, 500)
) -> ImageArray:
    """Horizontal stacked bars of dollars by kind of token, on one shared scale."""
    height = max(size[1], 190 + 80 * len(bars))
    img = _canvas((size[0], height))
    left, right = 330, 220
    _text(img, title or "Where the money goes", (30, 45), 0.9)
    x = 30
    for name, colour in PART_COLOURS.items():
        cv2.rectangle(img, (x, 70), (x + 18, 88), colour, -1)
        _text(img, f"{name} tokens", (x + 26, 86), 0.55)
        x += 60 + cv2.getTextSize(f"{name} tokens", _FONT, 0.55, 1)[0][0]
    top = max((b.total for b in bars), default=0.0)
    if top <= 0:
        _text(img, "no calls", (30, 150))
        return img
    span = size[0] - left - right
    for i, bar in enumerate(bars):
        y = 130 + 80 * i
        _text(img, bar.label, (30, y + 30), 0.6)
        x0 = float(left)
        for name, colour in PART_COLOURS.items():
            value = bar.parts.get(name, 0.0)
            w = value / top * span
            if w >= 1:
                cv2.rectangle(img, (round(x0), y + 8), (round(x0 + w), y + 44), colour, -1)
            x0 += w
        share = bar.parts.get("output", 0.0) / bar.total if bar.total else 0.0
        _text(img, f"{_money(bar.total)}  output {share:.0%}", (round(x0) + 12, y + 33), 0.55)
    return img
