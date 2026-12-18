"""Eval cases: board photos with the events a perfect reading would produce.

Two sources, both compared *after* the item rules (what would land in the calendar):

- **Synthetic boards** (``tests/data/synthetic/board_NNN/truth.json``): the truth is a full
  ``WhiteboardReading``, rendered through :mod:`wbcal.rules` like a real reading.
- **Real photos** (``tests/data/real/<name>.jpg`` + ``<name>.truth.yaml``): hand-labelled events.
  ``check: true`` marks an unconfirmed label; it still counts for matching but not for tag
  calibration. ``uncertain: true`` says the item *should* be tagged ``[?]``.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from wbcal.calendar.base import EventFields
from wbcal.rules import (
    UNREADABLE_TITLE,
    DesiredEvent,
    ReadContext,
    RuleConfig,
    Tag,
    clean_title,
    render_reading,
)
from wbcal.synth.dataset import TRUTH_NAME, SyntheticTruth

REAL_SUFFIX = ".truth.yaml"


@dataclass(frozen=True)
class EventView:
    """One calendar event, reduced to what the eval compares."""

    title: str
    """Untagged title; empty for unreadable items."""
    tag: Tag | None
    """``None`` when the truth does not say which tag is right."""
    start_date: dt.date
    last_date: dt.date
    start_time: dt.time | None = None
    end_time: dt.time | None = None

    @classmethod
    def of_fields(cls, fields: EventFields, tag: Tag | None) -> EventView:
        title = "" if tag is Tag.UNREADABLE else clean_title(fields.title)
        start_time = fields.start.time() if isinstance(fields.start, dt.datetime) else None
        end_time = fields.end.time() if isinstance(fields.end, dt.datetime) else None
        return cls(title, tag, fields.start_date, fields.last_date, start_time, end_time)

    @classmethod
    def of_desired(cls, event: DesiredEvent) -> EventView:
        return cls.of_fields(event.fields, event.tag)


@dataclass(frozen=True)
class EvalCase:
    name: str
    kind: str
    """``real`` or ``synthetic``."""
    image: Path
    today: dt.date
    events: tuple[EventView, ...]
    dates: frozenset[dt.date]
    """Every date shown on the board (the expected anchors)."""
    layout: str = ""
    notes: tuple[str, ...] = field(default=())


def _midpoint(dates: frozenset[dt.date]) -> dt.date:
    first, last = min(dates), max(dates)
    return first + (last - first) / 2


def synthetic_case(folder: Path, rules: RuleConfig) -> EvalCase:
    truth = SyntheticTruth.load(folder / TRUTH_NAME)
    rendered = render_reading(truth.reading, rules, ReadContext(model="truth", run_id=""))
    dates = frozenset(a.date for a in truth.reading.anchors)
    return EvalCase(
        name=folder.name,
        kind="synthetic",
        image=folder / truth.image,
        today=_midpoint(dates),
        events=tuple(EventView.of_desired(e) for e in rendered.events),
        dates=dates,
        layout=truth.format,
    )


def _time(value: object) -> dt.time | None:
    if value is None:
        return None
    hours, minutes = str(value).split(":")
    return dt.time(int(hours), int(minutes))


def _date(value: object) -> dt.date:
    return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))


def real_case(truth_file: Path, rules: RuleConfig) -> EvalCase:
    data: dict[str, Any] = yaml.safe_load(truth_file.read_text(encoding="utf-8"))
    name = truth_file.name.removesuffix(REAL_SUFFIX)
    first, last = _date(data["first_date"]), _date(data["last_date"])
    dates = frozenset(first + dt.timedelta(days=i) for i in range((last - first).days + 1))
    events: list[EventView] = []
    for item in data.get("events", []):
        if item.get("holiday_label") and not rules.include_holiday_labels:
            continue
        title = str(item["title"])
        if title == UNREADABLE_TITLE:
            tag: Tag | None = Tag.UNREADABLE
            title = ""
        elif item.get("check"):
            tag = None
        elif item.get("uncertain"):
            tag = Tag.UNCERTAIN
        else:
            tag = Tag.CLEAR
        start_time = _time(item.get("start_time"))
        end_time = _time(item.get("end_time"))
        if start_time is not None and end_time is None:
            start = dt.datetime.combine(dt.date(2000, 1, 1), start_time)
            end_time = (start + rules.default_duration).time()
        start_date = _date(item["date"])
        events.append(
            EventView(
                title=title,
                tag=tag,
                start_date=start_date,
                last_date=_date(item.get("end_date", start_date)),
                start_time=start_time,
                end_time=end_time,
            )
        )
    return EvalCase(
        name=name,
        kind="real",
        image=truth_file.with_name(f"{name}.jpg"),
        today=_date(data["today"]) if "today" in data else _midpoint(dates),
        events=tuple(events),
        dates=dates,
        layout=str(data.get("board", "")),
    )


def load_cases(roots: list[Path], rules: RuleConfig) -> list[EvalCase]:
    """Every case under ``roots``, sorted by name.

    A root may be a folder of real photos, a synthetic board or a folder of them, a test-case
    folder (``test_cases/test_case_1/``, one photo and its truth) or a folder of test cases
    (``test_cases/``), or a single ``*.truth.yaml`` file.
    """
    cases: list[EvalCase] = []
    for root in roots:
        if root.is_file() and root.name.endswith(REAL_SUFFIX):
            cases.append(real_case(root, rules))
            continue
        if (root / TRUTH_NAME).is_file():
            cases.append(synthetic_case(root, rules))
            continue
        for path in sorted(root.iterdir()):
            if path.is_dir() and (path / TRUTH_NAME).is_file():
                cases.append(synthetic_case(path, rules))
            elif path.is_dir():
                cases += [real_case(p, rules) for p in sorted(path.glob(f"*{REAL_SUFFIX}"))]
            elif path.name.endswith(REAL_SUFFIX):
                cases.append(real_case(path, rules))
    return cases
