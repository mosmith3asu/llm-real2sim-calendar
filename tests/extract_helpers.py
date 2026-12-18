"""Helpers for extractor and eval tests: tiny images, configs and perturbed readings."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from tests.factories import TZ, board_event, reading
from wbcal.contract import DateAnchor, Legibility, WhiteboardReading
from wbcal.extract.claude import ExtractorConfig, TierSettings
from wbcal.extract.image import BoardImage, prepare_image
from wbcal.rules import RuleConfig

FAST = "claude-haiku-5-5"
STRONG = "claude-opus-5-5"
CONFIG = ExtractorConfig(
    fast=TierSettings(FAST, "medium"), strong=TierSettings(STRONG, "high"), timezone="UTC"
)
RULES = RuleConfig(tz=TZ)
TODAY = dt.date(2026, 11, 5)
FIRST_SUNDAY = dt.date(2026, 11, 1)


def tiny_image(seed: int = 0) -> BoardImage:
    rng = np.random.default_rng(seed)
    frame = rng.integers(0, 255, size=(40, 60, 3), dtype=np.uint8)
    return prepare_image(frame, find_board=False)


def good_reading() -> WhiteboardReading:
    d = dt.date
    return reading(
        [
            board_event("Dentist", d(2026, 11, 3), time="3:15", first_sunday=FIRST_SUNDAY),
            board_event("Camping", d(2026, 11, 6), d(2026, 11, 8), first_sunday=FIRST_SUNDAY),
            board_event("Book club", d(2026, 11, 10), first_sunday=FIRST_SUNDAY),
            board_event("Mom", d(2026, 11, 12), color="red", first_sunday=FIRST_SUNDAY),
            board_event("Run", d(2026, 11, 14), first_sunday=FIRST_SUNDAY),
        ],
        first_sunday=FIRST_SUNDAY,
    )


def misaligned(r: WhiteboardReading) -> WhiteboardReading:
    """The same reading with every anchor one day late (fails the weekday check)."""
    shifted = [
        DateAnchor(
            row=a.row,
            column=a.column,
            day_number=(a.date + dt.timedelta(days=1)).day,
            date=a.date + dt.timedelta(days=1),
        )
        for a in r.anchors
    ]
    return r.model_copy(update={"anchors": shifted})


def mostly_uncertain(r: WhiteboardReading) -> WhiteboardReading:
    events = [
        e.model_copy(update={"legibility": Legibility.UNCERTAIN}) if i < 2 else e
        for i, e in enumerate(r.events)
    ]
    return r.model_copy(update={"events": events})


def write_test_case(folder: Path, r: WhiteboardReading, name: str = "case") -> Path:
    """A test-case folder (``<name>.jpg`` + ``<name>.truth.yaml``) whose truth is ``r``."""
    import cv2
    import yaml

    from wbcal.rules import ReadContext, render_reading

    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(5)
    cv2.imwrite(str(folder / f"{name}.jpg"), rng.integers(0, 255, (90, 120, 3), dtype=np.uint8))
    rendered = render_reading(r, RULES, ReadContext(model="truth", run_id=""))
    events = []
    for e in rendered.events:
        f = e.fields
        item: dict[str, object] = {
            "date": f.start_date.isoformat(),
            "title": f.title,
            "end_date": f.last_date.isoformat(),
        }
        if isinstance(f.start, dt.datetime) and isinstance(f.end, dt.datetime):
            item["start_time"] = f.start.strftime("%H:%M")
            item["end_time"] = f.end.strftime("%H:%M")
        events.append(item)
    dates = sorted(a.date for a in r.anchors)
    truth = {
        "first_date": dates[0].isoformat(),
        "last_date": dates[-1].isoformat(),
        "today": TODAY.isoformat(),
        "events": events,
    }
    (folder / f"{name}.truth.yaml").write_text(yaml.safe_dump(truth), encoding="utf-8")
    return folder
