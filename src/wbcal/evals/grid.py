"""Model x effort grid: accuracy and cost of each model at each effort (``wbcal eval-grid``).

By default each cell is read on its own: one model at one effort, never escalated
(``TierMode.FAST_ONLY``), ``repeat`` times per board, so the matrices show how each model-effort
pair does by itself and how much its reads vary. With ``escalate=True`` each cell instead runs
the normal two-tier read (``TierMode.TIERED``) with that model and effort as the *first* read,
escalating with the configured strategy to the strong tier from settings.

The output is two matrices, rows = models and columns = efforts:

- **accuracy**: event F1 against the hand-labelled truth. An event counts as correct when its
  start date matches and its title is close enough (case, punctuation and small spelling
  differences ignored; :mod:`wbcal.evals.metrics`).
- **net score**: ``(TP - FP - FN) / N`` with N the truth events, a stricter, simpler number
  where every missed and every extra event costs 1/N.
- **cost**: mean dollars per board at standard (non-batch) prices (escalations included when
  on), whether the reads were paid for now or replayed from recordings.

Every read is also kept raw (:func:`read_records`, written as ``<stem>-reads.jsonl``): the full
API response of each call (with the model's reasoning summary when ``thinking_display`` is
``summarized``), the reading, the events it would create and the per-read counts, so any
measure can be recomputed later without paying for the reads again.

With more than one read per board, the accuracy matrix also shows the spread of F1 between
reads (standard deviation), and the details give the lowest and highest read.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from wbcal.budget import BudgetLedger, cost_of
from wbcal.config import Effort, EscalationStrategy, ThinkingDisplay
from wbcal.evals.cases import EvalCase, EventView
from wbcal.evals.metrics import Totals, score_case
from wbcal.evals.runner import CaseResult, run_eval
from wbcal.extract.base import TierMode
from wbcal.extract.claude import ExtractorConfig, TierSettings
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.transport import Transport, TransportResult
from wbcal.rules import RuleConfig
from wbcal.vision.filters import ImageFilters
from wbcal.vision.frames import ImageArray

GRID_MODELS: tuple[str, ...] = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
GRID_EFFORTS: tuple[Effort, ...] = ("low", "medium", "high")

MODEL_LABEL = {
    "claude-haiku-5-5": "Haiku 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-opus-5-5": "Opus 5.5",
}


class CapturingTransport:
    """Passes requests through and keeps every request and response, by request key."""

    def __init__(self, inner: Transport) -> None:
        self.inner = inner
        self.calls: dict[str, tuple[ClaudeRequest, TransportResult]] = {}

    def send(self, request: ClaudeRequest) -> TransportResult:
        result = self.inner.send(request)
        self.calls[request.key] = (request, result)
        return result


@dataclass(frozen=True)
class GridCell:
    model: str
    effort: Effort
    results: tuple[CaseResult, ...]

    @property
    def read(self) -> list[CaseResult]:
        return [r for r in self.results if r.extraction is not None]

    @property
    def failed(self) -> int:
        return len(self.results) - len(self.read)

    @property
    def totals(self) -> Totals:
        total = Totals()
        for result in self.results:
            if result.score is not None:
                total.add(result.score)
        return total

    def _per_read(self) -> list[Totals]:
        totals = []
        for r in self.results:
            if r.score is not None:
                total = Totals()
                total.add(r.score)
                totals.append(total)
        return totals

    @property
    def read_f1s(self) -> list[float]:
        """F1 of each read on its own (one per board per sample)."""
        return [t.f1 for t in self._per_read()]

    @property
    def read_net_scores(self) -> list[float]:
        return [t.net_score for t in self._per_read()]

    @property
    def net_score_sd(self) -> float:
        scores = self.read_net_scores
        return statistics.stdev(scores) if len(scores) > 1 else 0.0

    @property
    def f1_sd(self) -> float:
        f1s = self.read_f1s
        return statistics.stdev(f1s) if len(f1s) > 1 else 0.0

    @property
    def first_read_totals(self) -> Totals:
        """The same boards scored on the first read alone (before any escalation)."""
        total = Totals()
        for r in self.results:
            if r.extraction is None:
                continue
            rendered = r.extraction.fast_rendered or r.extraction.rendered
            predicted = [EventView.of_desired(e) for e in rendered.events]
            total.add(score_case(predicted, r.case.events, rendered.window, r.case.dates))
        return total

    @property
    def cost_per_board(self) -> float:
        read = self.read
        return sum(r.list_cost_usd for r in read) / len(read) if read else 0.0

    @property
    def escalated(self) -> int:
        return sum(1 for r in self.read if r.extraction is not None and r.extraction.escalated)

    @property
    def paid_usd(self) -> float:
        return sum(r.paid_usd for r in self.results)

    @property
    def latency_s(self) -> float:
        read = self.read
        return sum(r.latency_s for r in read) / len(read) if read else 0.0


@dataclass
class GridRun:
    config: ExtractorConfig
    """The base config; each cell replaces its fast tier."""
    cases: tuple[EvalCase, ...]
    models: tuple[str, ...]
    efforts: tuple[Effort, ...]
    repeat: int = 1
    live: bool = False
    escalate: bool = False
    started: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))
    cells: list[GridCell] = field(default_factory=list)
    calls: dict[str, tuple[ClaudeRequest, TransportResult]] = field(default_factory=dict)
    """Every call made or replayed, by request key (for the raw per-read records)."""

    def cell(self, model: str, effort: Effort) -> GridCell | None:
        return next((c for c in self.cells if (c.model, c.effort) == (model, effort)), None)

    @property
    def paid_usd(self) -> float:
        return sum(c.paid_usd for c in self.cells)


def cell_config(base: ExtractorConfig, model: str, effort: Effort) -> ExtractorConfig:
    """``base`` with its first read done by ``model`` at ``effort``; escalation unchanged."""
    return replace(base, fast=TierSettings(model, effort))


def run_grid(
    cases: Sequence[EvalCase],
    transport: Transport,
    config: ExtractorConfig,
    rules: RuleConfig,
    *,
    models: Sequence[str] = GRID_MODELS,
    efforts: Sequence[Effort] = GRID_EFFORTS,
    strategy: EscalationStrategy = EscalationStrategy.MODEL,
    escalate: bool = False,
    thinking_display: ThinkingDisplay | None = None,
    ledger: BudgetLedger | None = None,
    repeat: int = 1,
    max_cost_usd: float | None = None,
    live: bool = False,
    run_id: str = "",
    filters: ImageFilters | None = None,
    on_cell: Callable[[GridCell], None] | None = None,
) -> GridRun:
    """Read every case with every (model, effort) and score the readings.

    Without ``escalate`` each cell is that model and effort alone; with it, the first read of
    a two-tier read that escalates with ``strategy``. ``thinking_display`` overrides the
    config's (``summarized`` keeps a summary of each read's reasoning).

    ``max_cost_usd`` caps what the whole grid may pay; cells past it report errors.
    """
    base = replace(config, escalation=strategy)
    if thinking_display is not None:
        base = replace(base, thinking_display=thinking_display)
    capture = CapturingTransport(transport)
    grid = GridRun(
        config=base,
        cases=tuple(cases),
        models=tuple(models),
        efforts=tuple(efforts),
        repeat=repeat,
        live=live,
        escalate=escalate,
    )
    grid.calls = capture.calls
    mode = TierMode.TIERED if escalate else TierMode.FAST_ONLY
    for model in models:
        for effort in efforts:
            left = None if max_cost_usd is None else max(0.0, max_cost_usd - grid.paid_usd)
            run = run_eval(
                cases,
                [mode],
                capture,
                cell_config(base, model, effort),
                rules,
                ledger=ledger,
                repeat=repeat,
                max_cost_usd=left,
                live=live,
                run_id=run_id,
                filters=filters,
            )
            cell = GridCell(model, effort, tuple(run.results))
            grid.cells.append(cell)
            if on_cell is not None:
                on_cell(cell)
    return grid


# ---------------------------------------------------------------- output


def _label(model: str) -> str:
    return MODEL_LABEL.get(model, model)


def _matrix(grid: GridRun, title: str, value: Callable[[GridCell], str]) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| Model \\ effort | " + " | ".join(grid.efforts) + " |",
        "|---|" + "---|" * len(grid.efforts),
    ]
    for model in grid.models:
        cells = []
        for effort in grid.efforts:
            cell = grid.cell(model, effort)
            cells.append(value(cell) if cell is not None and cell.read else "n/a")
        lines.append(f"| {_label(model)} | " + " | ".join(cells) + " |")
    return lines


def _accuracy(cell: GridCell) -> str:
    t = cell.totals
    spread = f" ± {cell.f1_sd:.3f}" if len(cell.read_f1s) > 1 else ""
    text = f"{t.f1:.3f}{spread} ({t.tp}/{t.tp + t.fn})"
    return text + (f", {cell.failed} failed" if cell.failed else "")


def _net_score(cell: GridCell) -> str:
    t = cell.totals
    spread = f" ± {cell.net_score_sd:.3f}" if len(cell.read_net_scores) > 1 else ""
    return f"{t.net_score:.3f}{spread} ({t.tp} - {t.fp} - {t.fn})"


def _cost(cell: GridCell) -> str:
    return f"${cell.cost_per_board:.4f}"


def render_grid(grid: GridRun) -> str:
    """Markdown: the two matrices, then one detail row per cell."""
    cfg = grid.config
    names = ", ".join(c.name for c in grid.cases)
    reads = len(grid.cases) * grid.repeat
    lines = [
        f"# Model x effort grid: {cfg.prompt_version} on {grid.started.date().isoformat()}",
        "",
        (
            f"Boards: {names} ({reads} read(s) per cell). Escalation: `{cfg.escalation.value}` "
            f"strategy to {_label(cfg.strong.model)} at `{cfg.strong.effort}` effort when more "
            f"than {cfg.escalate_uncertain_ratio:.0%} of events are tagged or the dates do not "
            "align."
            if grid.escalate
            else f"Boards: {names} ({reads} read(s) per cell). Each cell is one model at one "
            "effort on its own: no escalation, no second tier."
        ),
        "",
        *_matrix(
            grid,
            "Accuracy (event F1 over all reads"
            + (", ± SD between reads" if grid.repeat > 1 else "")
            + "; correct / labelled events in brackets)",
            _accuracy,
        ),
        "",
        *_matrix(
            grid,
            "Net score ((correct - extra - missed) / truth events"
            + (", ± SD between reads" if grid.repeat > 1 else "")
            + "; counts in brackets)",
            _net_score,
        ),
        "",
        *_matrix(
            grid,
            "Cost per board (USD, standard prices"
            + (", escalations included)" if grid.escalate else ", one read)"),
            _cost,
        ),
        "",
        "### Details",
        "",
        "| Model | Effort | F1 | Precision | Recall | Worst / best read | First-read F1 "
        "| Time accuracy | Escalated | Cost per board | Latency per board |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cell in grid.cells:
        if not cell.read:
            reason = next((r.error for r in cell.results if r.error), "no reads")
            lines.append(f"| {_label(cell.model)} | {cell.effort} | n/a ({reason}) ||||||||| ")
            continue
        t, first, f1s = cell.totals, cell.first_read_totals, cell.read_f1s
        lines.append(
            f"| {_label(cell.model)} | {cell.effort} | {t.f1:.3f} | {t.precision:.3f} "
            f"| {t.recall:.3f} | {min(f1s):.3f} / {max(f1s):.3f} | {first.f1:.3f} "
            f"| {t.time_accuracy:.0%} "
            f"| {cell.escalated}/{len(cell.read)} | ${cell.cost_per_board:.4f} "
            f"| {cell.latency_s:.1f} s |"
        )
    lines += [
        "",
        "An event is correct when its start date matches and its title is close enough "
        "(case, punctuation and small spelling differences ignored). Holiday labels are "
        "skipped on both sides (rule R8).",
        "",
    ]
    if grid.live:
        lines.append(f"Paid for this run: ${grid.paid_usd:.4f}.")
    return "\n".join(lines)


def grid_rows(grid: GridRun) -> list[dict[str, Any]]:
    """One flat row per cell, for CSV and JSON."""
    rows: list[dict[str, Any]] = []
    for cell in grid.cells:
        t, first = cell.totals, cell.first_read_totals
        rows.append(
            {
                "model": cell.model,
                "effort": cell.effort,
                "reads": len(cell.read),
                "failed": cell.failed,
                "f1": round(t.f1, 4),
                "precision": round(t.precision, 4),
                "recall": round(t.recall, 4),
                "correct": t.tp,
                "extra": t.fp,
                "missed": t.fn,
                "f1_sd": round(cell.f1_sd, 4),
                "f1_per_read": [round(f, 4) for f in cell.read_f1s],
                "net_score": round(t.net_score, 4),
                "net_score_sd": round(cell.net_score_sd, 4),
                "net_score_per_read": [round(v, 4) for v in cell.read_net_scores],
                "first_read_f1": round(first.f1, 4),
                "time_accuracy": round(t.time_accuracy, 4),
                "escalated": cell.escalated,
                "cost_per_board_usd": round(cell.cost_per_board, 6),
                "latency_s": round(cell.latency_s, 2),
            }
        )
    return rows


def _event(e: EventView) -> dict[str, Any]:
    return {
        "title": e.title,
        "tag": e.tag.value if e.tag is not None else None,
        "start_date": e.start_date.isoformat(),
        "last_date": e.last_date.isoformat(),
        "start_time": e.start_time.isoformat() if e.start_time else None,
        "end_time": e.end_time.isoformat() if e.end_time else None,
    }


def _thinking(message: dict[str, Any]) -> str:
    return "\n\n".join(
        str(block.get("thinking") or "")
        for block in message.get("content", [])
        if block.get("type") == "thinking" and block.get("thinking")
    )


def read_records(grid: GridRun) -> list[dict[str, Any]]:
    """One self-contained record per read: what was asked, what came back, how it scored.

    ``calls`` holds every API call of the read (a date re-ask or an escalation adds one), each
    with the request summary and the full response (``content`` includes the ``thinking``
    blocks, ``usage`` the tokens). ``thinking`` repeats the reasoning text for convenience.
    """
    records: list[dict[str, Any]] = []
    for cell in grid.cells:
        for r in cell.results:
            record: dict[str, Any] = {
                "case": r.case.name,
                "model": cell.model,
                "effort": cell.effort,
                "sample": r.sample,
                "mode": r.mode.value,
                "error": r.error,
            }
            if r.score is not None:
                t = Totals()
                t.add(r.score)
                record.update(
                    correct=t.tp,
                    extra=t.fp,
                    missed=t.fn,
                    wrong_date=r.score.wrong_date,
                    f1=round(t.f1, 4),
                    net_score=round(t.net_score, 4),
                    times_correct=r.score.times_correct,
                    times_total=r.score.times_total,
                )
            if r.extraction is not None:
                ex = r.extraction
                calls = []
                for a in ex.attempts:
                    request, result = grid.calls.get(a.request_key, (None, None))
                    message = result.message.to_dict(mode="json") if result else None
                    calls.append(
                        {
                            "tier": a.tier.value,
                            "request_key": a.request_key,
                            "request": request.describe() if request else None,
                            "stop_reason": a.stop_reason,
                            "cost_usd": round(a.cost_usd, 6),
                            "list_cost_usd": round(cost_of(a.usage, a.model), 6),
                            "latency_s": round(a.latency_s, 2),
                            "replayed": a.replayed,
                            "alignment_ok": a.alignment_ok,
                            "thinking": _thinking(message) if message else "",
                            "response": message,
                        }
                    )
                record.update(
                    escalated=ex.escalated,
                    escalation_reasons=list(ex.escalation_reasons),
                    reading=ex.reading.model_dump(mode="json"),
                    events=[_event(EventView.of_desired(e)) for e in ex.rendered.events],
                    calls=calls,
                )
            records.append(record)
    return records


def grid_csv(grid: GridRun) -> str:
    rows = grid_rows(grid)
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return out.getvalue()


def write_grid(grid: GridRun, folder: Path) -> list[Path]:
    """Write ``<stem>.md``, ``.csv``, ``.json`` (the matrices) and ``-reads.jsonl`` (raw reads)."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{grid.started.date().isoformat()}-grid-{grid.config.prompt_version}"
    md, csv_path, js = (folder / f"{stem}{ext}" for ext in (".md", ".csv", ".json"))
    md.write_text(render_grid(grid), encoding="utf-8")
    reads = folder / f"{stem}-reads.jsonl"
    reads.write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in read_records(grid)),
        encoding="utf-8",
    )
    csv_path.write_text(grid_csv(grid), encoding="utf-8")

    def matrix(value: Callable[[GridCell], float]) -> list[list[float | None]]:
        rows: list[list[float | None]] = []
        for model in grid.models:
            row: list[float | None] = []
            for effort in grid.efforts:
                cell = grid.cell(model, effort)
                row.append(round(value(cell), 6) if cell is not None and cell.read else None)
            rows.append(row)
        return rows

    data = {
        "models": list(grid.models),
        "efforts": list(grid.efforts),
        "cases": [c.name for c in grid.cases],
        "escalate": grid.escalate,
        "repeat": grid.repeat,
        "strategy": grid.config.escalation.value if grid.escalate else None,
        "thinking_display": grid.config.thinking_display,
        "strong_tier": {"model": grid.config.strong.model, "effort": grid.config.strong.effort},
        "accuracy_f1": matrix(lambda c: c.totals.f1),
        "accuracy_f1_sd": matrix(lambda c: c.f1_sd),
        "net_score": matrix(lambda c: c.totals.net_score),
        "net_score_sd": matrix(lambda c: c.net_score_sd),
        "cost_per_board_usd": matrix(lambda c: c.cost_per_board),
        "cells": grid_rows(grid),
    }
    js.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return [md, csv_path, js, reads]


def plot_heatmap(
    grid: GridRun,
    title: str,
    value: Callable[[GridCell], float],
    text: Callable[[float], str],
    *,
    higher_is_better: bool,
) -> ImageArray:
    """One matrix as a coloured table (green = better), drawn with OpenCV like the other charts."""
    import cv2
    import numpy as np

    cell_w, cell_h, left, top = 170, 80, 140, 90
    width = left + cell_w * len(grid.efforts) + 20
    height = top + cell_h * len(grid.models) + 20
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    font = cv2.FONT_HERSHEY_SIMPLEX
    ink = (40, 40, 40)
    cv2.putText(image, title, (12, 30), font, 0.6, ink, 1, cv2.LINE_AA)
    values = {(c.model, c.effort): value(c) for c in grid.cells if c.read}
    low, high = (min(values.values()), max(values.values())) if values else (0.0, 1.0)
    for j, effort in enumerate(grid.efforts):
        x = left + j * cell_w + 10
        cv2.putText(image, f"effort {effort}", (x, top - 12), font, 0.5, ink, 1, cv2.LINE_AA)
    for i, model in enumerate(grid.models):
        y = top + i * cell_h
        cv2.putText(image, _label(model), (10, y + cell_h // 2 + 5), font, 0.5, ink, 1, cv2.LINE_AA)
        for j, effort in enumerate(grid.efforts):
            x = left + j * cell_w
            v = values.get((model, effort))
            colour: tuple[int, int, int] = (230, 230, 230)
            if v is not None:
                share = (v - low) / (high - low) if high > low else 1.0
                good = share if higher_is_better else 1.0 - share
                # Red (worse) to green (better), BGR.
                colour = (90, int(120 + 110 * good), int(230 - 140 * good))
            cv2.rectangle(image, (x, y), (x + cell_w - 4, y + cell_h - 4), colour, -1)
            label = text(v) if v is not None else "n/a"
            cv2.putText(
                image, label, (x + 14, y + cell_h // 2 + 6), font, 0.65, ink, 2, cv2.LINE_AA
            )
    return image


def write_grid_plots(grid: GridRun, folder: Path) -> list[Path]:
    """Accuracy, net score and cost heatmaps as PNGs."""
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{grid.started.date().isoformat()}-grid-{grid.config.prompt_version}"
    charts = [
        (
            f"{stem}-accuracy.png",
            plot_heatmap(
                grid,
                "Accuracy (event F1)",
                lambda c: c.totals.f1,
                lambda v: f"{v:.3f}",
                higher_is_better=True,
            ),
        ),
        (
            f"{stem}-net-score.png",
            plot_heatmap(
                grid,
                "Net score ((TP - FP - FN) / N)",
                lambda c: c.totals.net_score,
                lambda v: f"{v:.3f}",
                higher_is_better=True,
            ),
        ),
        (
            f"{stem}-cost.png",
            plot_heatmap(
                grid,
                "Cost per board (USD)",
                lambda c: c.cost_per_board,
                lambda v: f"${v:.4f}",
                higher_is_better=False,
            ),
        ),
    ]
    written = []
    for name, picture in charts:
        path = folder / name
        cv2.imwrite(str(path), picture)
        written.append(path)
    return written
