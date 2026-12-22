"""Markdown eval reports, written to ``docs/evals/<date>-<model>-<prompt>.md``."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from wbcal.budget import cost_of
from wbcal.evals.cases import EventView
from wbcal.evals.metrics import EXACT_TITLE, CaseScore, Totals, agreement, match_events, score_case
from wbcal.evals.runner import CaseResult, EvalRun
from wbcal.extract.base import Tier, TierMode
from wbcal.prompts import prompt_digest
from wbcal.rules import Tag

MODE_LABEL = {
    TierMode.FAST_ONLY: "Fast only",
    TierMode.STRONG_ONLY: "Strong only",
    TierMode.TIERED: "Two-tier",
    TierMode.TIERED_MODEL: "Two-tier, model escalation",
    TierMode.TIERED_EFFORT: "Two-tier, effort escalation",
    TierMode.TIERED_REGION: "Two-tier, region escalation",
}


def report_path(run: EvalRun, folder: Path) -> Path:
    model = run.config.fast.model if TierMode.STRONG_ONLY not in run.modes else "tiers"
    if run.modes == (TierMode.STRONG_ONLY,):
        model = run.config.strong.model
    name = f"{run.started.date().isoformat()}-{model}-{run.config.prompt_version}.md"
    return folder / name


def totals(results: Sequence[CaseResult]) -> Totals:
    total = Totals()
    for result in results:
        if result.score is not None:
            total.add(result.score)
    return total


def _pct(value: float) -> str:
    return f"{value:.1%}"


def _row(mode: TierMode, results: Sequence[CaseResult]) -> str:
    t = totals(results)
    ok = [r for r in results if r.extraction is not None]
    boards = len(results)
    failed = boards - len(ok)
    cost = sum(r.list_cost_usd for r in ok) / len(ok) if ok else 0.0
    latency = sum(r.latency_s for r in ok) / len(ok) if ok else 0.0
    tag_p, tag_r = t.tag_calibration()
    escalated = sum(r.extraction.escalated for r in ok if r.extraction is not None)
    esc = _pct(escalated / len(ok)) if mode.is_tiered and ok else "-"
    return (
        f"| {MODE_LABEL[mode]} | {len(ok)}/{boards}{f' ({failed} failed)' if failed else ''} "
        f"| {t.f1:.3f} | {t.net_score:.3f} | {t.precision:.3f} | {t.recall:.3f} "
        f"| {_pct(t.date_accuracy)} | {t.dates_exact}/{t.cases} | {t.title_similarity:.1f} "
        f"| {_pct(t.time_accuracy)} | {tag_p:.2f} / {tag_r:.2f} | {esc} "
        f"| ${cost:.4f} | {latency:.1f} s |"
    )


SUMMARY_HEADER = (
    "| Mode | Boards read | F1 | Score | Precision | Recall | Date accuracy | All dates anchored "
    "| Title similarity | Time accuracy | Tag precision / recall | Escalated | Cost per board "
    "| Latency per board |\n"
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"
)


def render_report(run: EvalRun, *, details: bool = False) -> str:
    cfg = run.config
    kinds: dict[str, int] = {}
    for case in run.cases:
        kinds[case.kind] = kinds.get(case.kind, 0) + 1
    dataset = ", ".join(f"{n} {kind}" for kind, n in sorted(kinds.items()))
    region_digest = prompt_digest(cfg.region_prompt_version)
    lines = [
        f"# Eval: {cfg.prompt_version} on {run.started.date().isoformat()}",
        "",
        f"- Prompt: `{cfg.prompt_version}` (digest `{prompt_digest(cfg.prompt_version)}`)",
        f"- Fast tier: `{cfg.fast.model}`, effort `{cfg.fast.effort}`",
        f"- Strong tier: `{cfg.strong.model}`, effort `{cfg.strong.effort}`",
        f"- Escalation threshold: more than {cfg.escalate_uncertain_ratio:.0%} of events tagged",
        f"- Escalation strategy of `tiered`: `{cfg.escalation}`; effort escalation re-reads "
        f"with `{cfg.fast.model}` at effort `{cfg.escalated_effort}`; region escalation uses "
        f"prompt `{cfg.region_prompt_version}` (digest `{region_digest}`)",
        f"- Boards: {dataset}; repeats: {run.repeat}",
        "- Responses: " + ("live calls, recorded" if run.live else "replayed from recordings"),
        f"- Paid in this run: ${run.paid_usd:.4f} (replayed calls are free)",
        "",
        "## Summary",
        "",
        "Events are compared after the item rules (what would land in the calendar). Cost per "
        "board is at standard prices from the recorded `usage`, so modes compare fairly even "
        "when calls were replayed or batched. Score = (TP - FP - FN) / N, where N is the number "
        "of events on the boards.",
        "",
        SUMMARY_HEADER,
    ]
    lines += [_row(mode, run.for_mode(mode)) for mode in run.modes]

    if run.repeat > 1:
        lines += ["", "## Read-to-read agreement", ""]
        lines += ["| Mode | Mean agreement (F1 between repeats) |", "|---|---|"]
        for mode in run.modes:
            first = {r.case.name: r for r in run.for_mode(mode, 0) if r.extraction}
            scores = [
                agreement(first[r.case.name].predicted, r.predicted)
                for sample in range(1, run.repeat)
                for r in run.for_mode(mode, sample)
                if r.extraction and r.case.name in first
            ]
            mean = sum(scores) / len(scores) if scores else 0.0
            lines.append(f"| {MODE_LABEL[mode]} | {mean:.3f} |")

    escalated = [
        (mode, r.case.name, r.extraction.escalation_reasons)
        for mode in run.modes
        if mode.is_tiered
        for r in run.for_mode(mode)
        if r.extraction is not None and r.extraction.escalated
    ]
    if escalated:
        lines += ["", "## Escalations", ""]
        lines += [
            f"- {MODE_LABEL[mode]}, `{name}`: {'; '.join(reasons)}"
            for mode, name, reasons in escalated
        ]
    lines += render_strategy_comparison(run)

    lines += ["", "## Per board", ""]
    lines += [
        "| Board | Mode | Events (truth) | TP | FP | FN | Wrong date | All dates anchored "
        "| Tier used | Cost |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for mode in run.modes:
        for r in run.for_mode(mode):
            if r.score is None or r.extraction is None:
                lines.append(
                    f"| {r.case.name} | {MODE_LABEL[mode]} | {len(r.case.events)} "
                    f"| - | - | - | - | - | - | {r.error} |"
                )
                continue
            s = r.score
            lines.append(
                f"| {r.case.name} | {MODE_LABEL[mode]} | {len(r.case.events)} "
                f"| {s.true_positives} | {s.false_positives} | {s.false_negatives} "
                f"| {s.wrong_date} | {'yes' if s.dates_exact else 'no'} "
                f"| {r.extraction.tier.value} | ${r.list_cost_usd:.4f} |"
            )
    lines.append("")
    if details:
        lines += [render_details(run, mode) for mode in run.modes]
    return "\n".join(lines)


def _fast_score(result: CaseResult) -> CaseScore | None:
    """The score the fast reading would have had, for a board that was escalated."""
    extraction = result.extraction
    if extraction is None or extraction.fast_rendered is None:
        return None
    fast = extraction.fast_rendered
    predicted = tuple(EventView.of_desired(e) for e in fast.events)
    return score_case(predicted, result.case.events, fast.window, result.case.dates)


def _errors(score: CaseScore) -> int:
    return score.false_positives + score.false_negatives


def render_strategy_comparison(run: EvalRun) -> list[str]:
    """How each tiered mode's escalations changed the boards they touched (docs/escalation.md).

    Only boards that escalated and got a replacement reading count: the fast reading before
    and the escalated reading after are both scored, so the table isolates what the escalation
    itself bought and what it cost.
    """
    rows: list[str] = []
    for mode in run.modes:
        if not mode.is_tiered:
            continue
        before, after = Totals(), Totals()
        better = same = worse = 0
        extra_cost = 0.0
        tiers: dict[str, int] = {}
        for r in run.for_mode(mode):
            fast_score = _fast_score(r)
            if fast_score is None or r.score is None or r.extraction is None:
                continue
            before.add(fast_score)
            after.add(r.score)
            delta = _errors(fast_score) - _errors(r.score)
            better += delta > 0
            same += delta == 0
            worse += delta < 0
            extra_cost += sum(
                cost_of(a.usage, a.model) for a in r.extraction.attempts if a.tier is not Tier.FAST
            )
            tiers[r.extraction.tier.value] = tiers.get(r.extraction.tier.value, 0) + 1
        n = before.cases
        if n == 0:
            rows.append(f"| {MODE_LABEL[mode]} | 0 | - | - | - | - | - |")
            continue
        used = ", ".join(f"{tier} {count}" for tier, count in sorted(tiers.items()))
        rows.append(
            f"| {MODE_LABEL[mode]} | {n} ({used}) | {before.f1:.3f} -> {after.f1:.3f} "
            f"| {better} / {same} / {worse} | {before.tp + before.fn} "
            f"| ${extra_cost / n:.4f} | ${extra_cost:.4f} |"
        )
    if not rows:
        return []
    return [
        "",
        "## Escalation strategies",
        "",
        "Boards that escalated in each tiered mode, scored before (fast reading) and after "
        "(the escalated reading). Better / same / worse counts boards by false positives plus "
        "false negatives. The extra cost is every call after the fast read, at standard prices.",
        "",
        "| Mode | Boards escalated (tier used) | F1 before -> after | Better / same / worse "
        "| Events (truth) | Extra cost per escalation | Extra cost, total |",
        "|---|---|---|---|---|---|---|",
        *rows,
    ]


def write_report(run: EvalRun, folder: Path, *, details: bool = False) -> Path:
    path = report_path(run, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report(run, details=details), encoding="utf-8")
    return path


def _fmt_time(start: object, end: object) -> str:
    if start is None and end is None:
        return "all day"
    return f"{start}-{end}"


def render_details(run: EvalRun, mode: TierMode) -> str:
    """Every mismatch for one mode, item by item: tags, times, extra and missed events.

    Shows the model's own legibility, confidence and time text, so tagging and time errors can be
    traced to the prompt, the threshold (``WBCAL_UNCERTAIN_BELOW``) or the R4 time rule.
    """
    lines = [f"## Item details: {MODE_LABEL[mode]}", ""]
    for r in run.for_mode(mode):
        if r.extraction is None:
            continue
        predicted = r.predicted
        desired = r.extraction.rendered.events
        items = r.extraction.reading.events
        expected = r.case.events
        pairs = match_events(predicted, expected)
        notes: list[str] = []
        for i, j, score in pairs:
            p, e, d = predicted[i], expected[j], desired[i]
            item = items[d.source_index]
            raw = (
                f"read `{item.raw_text}` ({item.legibility.value}, confidence "
                f"{item.confidence:.2f}, time text {item.start_time_text!r}-"
                f"{item.end_time_text!r}, am/pm written {item.am_pm_written})"
            )
            misread = (bool(e.title) and score < EXACT_TITLE) or (p.start_time, p.end_time) != (
                e.start_time,
                e.end_time,
            )
            if e.tag is Tag.CLEAR and p.tag is not Tag.CLEAR and not misread:
                why = "; ".join(d.reasons) or "model's legibility or confidence"
                notes.append(f"- over-tagged `{d.fields.title}` on {p.start_date}: {why}; {raw}")
            elif e.tag is not None and e.tag is not Tag.CLEAR and p.tag is Tag.CLEAR:
                notes.append(f"- missed tag on `{e.title}` on {p.start_date}: {raw}")
            if (p.start_time, p.end_time) != (e.start_time, e.end_time):
                notes.append(
                    f"- time of `{e.title or 'unreadable'}` on {p.start_date}: got "
                    f"{_fmt_time(p.start_time, p.end_time)}, want "
                    f"{_fmt_time(e.start_time, e.end_time)}; {raw}"
                )
            if p.last_date != e.last_date:
                notes.append(
                    f"- span of `{e.title}`: ends {p.last_date}, want {e.last_date}; {raw}"
                )
        matched_p = {i for i, _, _ in pairs}
        matched_e = {j for _, j, _ in pairs}
        for i, p in enumerate(predicted):
            if i not in matched_p:
                item = items[desired[i].source_index]
                notes.append(
                    f"- extra `{desired[i].fields.title}` on {p.start_date} "
                    f"(raw `{item.raw_text}`, {item.medium})"
                )
        for j, e in enumerate(expected):
            if j not in matched_e:
                notes.append(f"- missed `{e.title or 'unreadable item'}` on {e.start_date}")
        if notes:
            lines += [f"### {r.case.name}", "", *notes, ""]
    return "\n".join(lines)
