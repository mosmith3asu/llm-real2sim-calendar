"""Side-by-side text of the fast and strong tiers' readings (``wbcal extract --show-tiers``)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from wbcal.extract.base import Extraction, Tier
from wbcal.rules import RenderedReading

_WIDTH = 38


def _when(start: dt.date | dt.datetime) -> str:
    if isinstance(start, dt.datetime):
        return start.strftime("%m-%d %H:%M")
    return start.strftime("%m-%d")


def _lines(rendered: RenderedReading) -> dict[dt.date, list[str]]:
    by_day: dict[dt.date, list[str]] = {}
    for event in sorted(rendered.events, key=lambda e: (e.start_date, e.fields.title)):
        by_day.setdefault(event.start_date, []).append(
            f"{_when(event.fields.start)} {event.fields.title}"
        )
    return by_day


def _clip(text: str) -> str:
    return text if len(text) <= _WIDTH else text[: _WIDTH - 1] + "~"


def side_by_side(
    fast: RenderedReading | None,
    strong: RenderedReading | None,
    *,
    fast_cost: float = 0.0,
    strong_cost: float = 0.0,
    reasons: Sequence[str] = (),
    strong_label: str = "STRONG",
) -> str:
    """Two readings in columns, aligned by date; ``*`` marks rows that differ."""
    left = _lines(fast) if fast is not None else {}
    right = _lines(strong) if strong is not None else {}
    out = [
        f"{'FAST (' + f'${fast_cost:.4f})':<{_WIDTH}}   {strong_label} (${strong_cost:.4f})",
        f"{'-' * _WIDTH}   {'-' * _WIDTH}",
    ]
    for day in sorted(set(left) | set(right)):
        a, b = left.get(day, []), right.get(day, [])
        for i in range(max(len(a), len(b))):
            x = _clip(a[i]) if i < len(a) else ""
            y = _clip(b[i]) if i < len(b) else ""
            mark = "  " if x == y else " *"
            out.append(f"{x:<{_WIDTH}}{mark} {y}")
    if fast is None:
        out.append("(the fast tier was not used)")
    if strong is None and reasons:
        out.append("(the strong tier failed, so the fast reading was kept)")
    elif strong is None:
        out.append("(not escalated: the strong tier was not called)")
    else:
        tagged = f"{fast.tagged_ratio:.0%}" if fast is not None else "n/a"
        out.append(
            f"Tagged [?]/[!]: fast {tagged}, strong {strong.tagged_ratio:.0%}. "
            "* marks rows that differ."
        )
    if reasons:
        out.append("Escalated because: " + "; ".join(reasons))
    return "\n".join(out)


def format_tiers(extraction: Extraction) -> str:
    """The fast reading next to the reading that replaced it.

    Without an escalation there is only one reading; it is shown in the column of its tier.
    """
    fast = extraction.fast_rendered
    if fast is None and extraction.tier is Tier.FAST:
        fast = extraction.rendered
    strong = extraction.rendered if extraction.tier is not Tier.FAST else None
    return side_by_side(
        fast,
        strong,
        fast_cost=sum(a.cost_usd for a in extraction.attempts if a.tier is Tier.FAST),
        strong_cost=sum(a.cost_usd for a in extraction.attempts if a.tier is not Tier.FAST),
        reasons=extraction.escalation_reasons,
        strong_label=extraction.tier.value.upper(),
    )
