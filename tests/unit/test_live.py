"""The live loop (``wbcal run``): triggers, pacing, retries, the failure warning and clean-up."""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from tests.extract_helpers import CONFIG, RULES, STRONG, good_reading
from tests.factories import TZ, all_day, timed
from wbcal.budget import BudgetLedger, LedgerEntry, Limits, Purpose
from wbcal.calendar import (
    OWNER_PROP,
    STATUS_VALUE,
    CalendarBackend,
    CalendarError,
    CalendarEvent,
    EventFields,
    InMemoryCalendarBackend,
)
from wbcal.contract import WhiteboardReading
from wbcal.diff import plan_changes
from wbcal.extract import ClaudeExtractor
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest
from wbcal.live import (
    WARNING_TITLE,
    DryRunCalendar,
    HealthMonitor,
    LiveLoop,
    LoopConfig,
    Trigger,
    prune_checkpoints,
    prune_images,
    read_status,
)
from wbcal.live.dryrun import describe_when
from wbcal.live.service import Heartbeat, read_metrics, read_pulse
from wbcal.pipeline import Outcome, Pipeline, PipelineConfig, sqlite_checkpointer
from wbcal.pipeline.state import RunResult
from wbcal.rules import ReadContext, render_reading
from wbcal.vision.detector import Reason
from wbcal.vision.filters import ImageFilters
from wbcal.vision.frames import Frame, FrameSourceError, ImageArray

START = dt.datetime(2026, 11, 5, 9, 0, tzinfo=TZ)


class Clock:
    def __init__(self, now: dt.datetime = START) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=seconds)


@dataclass
class FakeDecision:
    reason: Reason
    board: np.ndarray

    @property
    def fire(self) -> bool:
        return self.reason.fires


class ScriptedDetector:
    """Returns the scripted verdict for each frame; frame ``i`` advances the clock 1 s."""

    def __init__(self, script: list[Reason], clock: Clock) -> None:
        self.script = script
        self.clock = clock

    def update(self, frame: Frame) -> FakeDecision:
        self.clock.advance(1)
        board = np.full((40, 60, 3), frame.index % 250, dtype=np.uint8)
        return FakeDecision(self.script[frame.index], board)

    def full_board(self, image: ImageArray) -> ImageArray:
        return image


class Frames:
    def __init__(self, count: int, fail_after: int | None = None) -> None:
        self.count = count
        self.fail_after = fail_after

    def frames(self) -> Iterator[Frame]:
        for i in range(self.count):
            if self.fail_after is not None and i >= self.fail_after:
                raise FrameSourceError("camera unplugged")
            image = np.full((40, 60, 3), i % 250, dtype=np.uint8)
            yield Frame(image=image, timestamp=float(i), index=i)


def extractor(answer: WhiteboardReading | str = "good", clock: Clock | None = None,
              ledger: BudgetLedger | None = None) -> ClaudeExtractor:  # fmt: skip
    def respond(request: ClaudeRequest) -> object:
        if answer == "refuse":
            return fake_message("", model=request.model, stop_reason="refusal")
        reading = good_reading() if answer == "good" else answer
        return fake_message(reading, model=request.model)

    return ClaudeExtractor(
        ScriptedTransport(respond),  # type: ignore[arg-type]
        CONFIG,
        RULES,
        ledger=ledger,
        clock=clock or (lambda: START),
    )


def make_loop(
    script: list[Reason],
    *,
    calendar: CalendarBackend | None = None,
    answer: WhiteboardReading | str = "good",
    ledger: BudgetLedger | None = None,
    daily: dt.time | None = None,
    clock: Clock | None = None,
    status_path: Path | None = None,
    source: Frames | None = None,
) -> tuple[LiveLoop, Clock, CalendarBackend]:
    clock = clock or Clock()
    calendar = calendar or InMemoryCalendarBackend()
    pipeline = Pipeline(
        extractor(answer, clock, ledger),
        calendar,
        PipelineConfig(rules=RULES, confirm_deletes_above=2),
        InMemorySaver(),
    )
    loop = LiveLoop(
        lambda: source or Frames(len(script)),
        lambda frame: ScriptedDetector(script, clock),  # type: ignore[arg-type,return-value]
        pipeline,
        HealthMonitor(calendar, clock),
        LoopConfig(daily_read_time=daily, reconnect_seconds=0),
        ledger=ledger,
        clock=clock,
        sleep=lambda s: None,
        status_path=status_path,
    )
    return loop, clock, calendar


FIRST, C, N, M = Reason.INITIAL, Reason.CHANGE, Reason.NO_CHANGE, Reason.MOTION


def warnings(calendar: CalendarBackend) -> list[CalendarEvent]:
    events = calendar.list_events(dt.date(2026, 10, 1), dt.date(2027, 1, 1))
    return [e for e in events if e.is_status]


# ----------------------------------------------------------------------------- triggers


def test_each_detected_change_is_read_once(tmp_path: Path) -> None:
    loop, _, calendar = make_loop([FIRST, N, N, M, C, N], status_path=tmp_path / "status.json")
    stats = loop.run()
    assert [t for t, _ in stats.results] == [Trigger.CHANGE, Trigger.CHANGE]
    assert [r.outcome for _, r in stats.results] == [Outcome.APPLIED, Outcome.NO_CHANGE]
    assert len(calendar.list_events(dt.date(2026, 11, 1), dt.date(2026, 12, 1))) == 5
    status = read_status(tmp_path / "status.json")
    assert status is not None and status.state == "ok" and status.reads == 2


def test_the_tuned_image_filters_are_applied_before_every_read() -> None:
    loop, _, _ = make_loop([FIRST, N, C, N])
    loop.config = dataclasses.replace(loop.config, image_filters=ImageFilters(sharpen=1.0))
    loop.run()
    transport = loop.pipeline.extractor.transport  # type: ignore[attr-defined]
    assert transport.requests
    assert {r.image.filters for r in transport.requests} == {"sharpen=1"}


def test_the_heartbeat_sees_every_frame_detection_and_reading(tmp_path: Path) -> None:
    loop, _, _ = make_loop([FIRST, N, N, M, C, N, N, N, N])
    loop.heartbeat = Heartbeat(
        tmp_path / "heartbeat.json", tmp_path / "metrics.jsonl", interval=0.0
    )
    stats = loop.run()
    assert (stats.frames, stats.detections, stats.reads) == (9, 2, 2)
    pulse = read_pulse(tmp_path / "heartbeat.json")
    assert pulse is not None and pulse.state == "ok"
    readings = [e for e in read_metrics(tmp_path / "metrics.jsonl") if e["kind"] == "reading"]
    assert [(e["trigger"], e["outcome"]) for e in readings] == [
        ("change", "applied"),
        ("change", "no_change"),
    ]


def test_pacing_delays_a_reading_and_the_newest_still_frame_is_read() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=10, min_seconds_between_calls=4))
    # Change at frame 1 comes 1 s after the initial read: it waits for the 4 s gap, and the
    # still frames in between replace its photo (frames 2-5), so frame 5's photo is read.
    loop, _, _ = make_loop([FIRST, C, N, N, N, N, N], ledger=ledger)
    stats = loop.run()
    assert len(stats.results) == 2
    assert stats.frames == 7
    assert len([e for e in ledger.entries if e.purpose is Purpose.LIVE]) == 2


def test_daily_read_happens_once_after_the_set_time() -> None:
    clock = Clock(dt.datetime(2026, 11, 5, 11, 59, 57, tzinfo=TZ))
    loop, _, _ = make_loop([N, N, N, N, N, N], daily=dt.time(12, 0), clock=clock)
    stats = loop.run()
    assert [t for t, _ in stats.results] == [Trigger.DAILY]


def test_a_change_after_noon_counts_as_the_daily_read() -> None:
    clock = Clock(dt.datetime(2026, 11, 5, 13, 0, tzinfo=TZ))
    loop, _, _ = make_loop([FIRST, N, N], daily=dt.time(12, 0), clock=clock)
    assert [t for t, _ in loop.run().results] == [Trigger.CHANGE]


def test_a_held_plan_gets_a_confirmation_reading() -> None:
    calendar = InMemoryCalendarBackend()
    first, _, _ = make_loop([FIRST], calendar=calendar)
    first.run()
    empty = good_reading().model_copy(update={"events": []})
    loop, _, _ = make_loop([C, N, N], calendar=calendar, answer=empty)
    stats = loop.run()
    assert [(t, r.outcome) for t, r in stats.results] == [
        (Trigger.CHANGE, Outcome.HELD),
        (Trigger.CONFIRM, Outcome.APPLIED),  # the second reading agrees: deletes go ahead
    ]
    assert calendar.events == []


# ----------------------------------------------------------------------------- failures (O1)


def test_failing_reads_are_retried_then_dropped_and_show_the_warning() -> None:
    loop, _, calendar = make_loop([FIRST] + [N] * 200, answer="refuse")
    stats = loop.run()
    assert len(stats.results) == 3  # first try + two retries, a minute apart
    assert all(r.outcome is Outcome.FAILED for _, r in stats.results)
    (warning,) = warnings(calendar)
    assert warning.fields.title == WARNING_TITLE
    assert warning.fields.all_day and warning.fields.start == START.date()
    assert "declined" in warning.fields.description


def test_the_warning_is_cleared_when_a_reading_works_again() -> None:
    calendar = InMemoryCalendarBackend()
    health = HealthMonitor(calendar, Clock())
    for _ in range(3):
        health.failure("reading failed: boom")
    assert health.down and len(warnings(calendar)) == 1
    health.failure("reading failed: boom")
    assert len(warnings(calendar)) == 1  # not duplicated
    health.success()
    assert warnings(calendar) == [] and not health.down


def test_a_warning_left_by_a_previous_run_is_cleared_on_the_first_success() -> None:
    calendar = InMemoryCalendarBackend()
    calendar.create_event(all_day(WARNING_TITLE, START.date()), {OWNER_PROP: STATUS_VALUE})
    HealthMonitor(calendar, Clock()).success()
    assert warnings(calendar) == []


def test_the_warning_moves_to_today_during_a_long_outage() -> None:
    calendar = InMemoryCalendarBackend()
    clock = Clock()
    health = HealthMonitor(calendar, clock)
    health.failure("budget", persistent=True)
    clock.advance(86400)
    health.failure("budget", persistent=True)
    (warning,) = warnings(calendar)
    assert warning.fields.start == START.date() + dt.timedelta(days=1)


def test_budget_reached_warns_straight_away_and_makes_no_call() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=0.001))
    ledger.record(LedgerEntry(at=START, model=STRONG, purpose=Purpose.LIVE, cost_usd=0.002,
                              input_tokens=1, output_tokens=1, cache_write_tokens=0,
                              cache_read_tokens=0))  # fmt: skip
    loop, _, calendar = make_loop([FIRST, N, N], ledger=ledger)
    stats = loop.run()
    assert stats.results == []
    (warning,) = warnings(calendar)
    assert "budget" in warning.fields.description


def test_camera_failures_count_and_the_source_is_reopened() -> None:
    loop, _, calendar = make_loop([FIRST, N, N], source=Frames(3, fail_after=0))
    stats = loop.run(max_reconnects=3)
    assert stats.frames == 0
    assert "camera unplugged" in warnings(calendar)[0].fields.description


class BrokenWrites(InMemoryCalendarBackend):
    def create_event(self, fields: EventFields, private: object) -> CalendarEvent:  # type: ignore[override]
        raise CalendarError("Google Calendar API error 500")


def test_google_errors_are_failures_and_nothing_crashes(tmp_path: Path) -> None:
    calendar = BrokenWrites()
    loop, _, _ = make_loop([FIRST] + [N] * 200, calendar=calendar, status_path=tmp_path / "s.json")
    stats = loop.run()
    assert stats.reads == 3 and stats.results == []
    status = read_status(tmp_path / "s.json")
    assert status is not None and status.state == "down"
    assert "500" in (status.reason or "")
    assert status.warning_error is not None  # the warning itself couldn't be written


# ----------------------------------------------------------------------------- the status event


def test_the_diff_engine_and_mcp_never_touch_the_status_event() -> None:
    status = CalendarEvent(
        id="s",
        fields=all_day(WARNING_TITLE, dt.date(2026, 11, 3)),
        private={OWNER_PROP: STATUS_VALUE},
    )
    assert status.is_status and not status.owned
    rendered = render_reading(good_reading(), RULES, ReadContext(model="m", run_id="r"))
    plan = plan_changes(rendered, [status])
    assert plan.deletes == ()


# ----------------------------------------------------------------------------- dry run


def test_dry_run_reads_the_calendar_but_writes_nothing() -> None:
    real = InMemoryCalendarBackend()
    real.add_unowned(all_day("Dentist", dt.date(2026, 11, 3)))
    dry = DryRunCalendar(real)
    loop, _, _ = make_loop([FIRST, N, C], calendar=dry)
    stats = loop.run()
    assert [r.outcome for _, r in stats.results] == [Outcome.APPLIED, Outcome.NO_CHANGE]
    writes = dry.take_writes()
    assert [w.action for w in writes] == ["create"] * 5
    assert "Dentist" in writes[0].describe()
    assert len(real.events) == 1
    assert len(dry.list_events(dt.date(2026, 11, 1), dt.date(2026, 12, 1))) == 6


def test_dry_run_update_and_delete_stay_local() -> None:
    real = InMemoryCalendarBackend()
    event = real.create_event(all_day("x", dt.date(2026, 11, 3)), {OWNER_PROP: "1"})
    dry = DryRunCalendar(real)
    dry.update_event(event.id, all_day("y", dt.date(2026, 11, 3)), {OWNER_PROP: "1"})
    assert dry.get_event(event.id).fields.title == "y"
    dry.delete_event(event.id)
    assert dry.list_events(dt.date(2026, 11, 1), dt.date(2026, 12, 1)) == []
    assert real.get_event(event.id).fields.title == "x"
    assert [w.action for w in dry.take_writes()] == ["update", "delete"]


def test_dry_run_lines_show_how_long_each_event_is() -> None:
    nov6 = dt.date(2026, 11, 6)
    assert describe_when(all_day("x", nov6)) == "2026-11-06 (all day)"
    assert describe_when(all_day("x", nov6, days=3)) == "2026-11-06 to 2026-11-08 (all day)"
    assert describe_when(timed("x", nov6, 19)) == "2026-11-06 19:00-20:00"
    assert describe_when(timed("x", nov6, 23, minutes=120)) == (
        "2026-11-06 23:00 to 2026-11-07 01:00"
    )


def test_a_dry_run_summary_does_not_say_applied() -> None:
    """Regression: `wbcal run --dry-run` printed "applied" though nothing was written."""
    result = RunResult(
        run_id="r",
        outcome=Outcome.APPLIED,
        reason=None,
        error=None,
        plan=None,
        applied={"create": 2},
        model=None,
        tier=None,
        escalation_reasons=(),
        calls=1,
        cost_usd=0.0,
    )
    assert result.summary().startswith("applied")
    assert result.summary(dry_run=True).startswith("dry run (not applied)")
    held = dataclasses.replace(result, outcome=Outcome.HELD)
    assert held.summary(dry_run=True).startswith("held")


# ----------------------------------------------------------------------------- retention (O2)


def test_old_photos_are_deleted(tmp_path: Path) -> None:
    old, new = tmp_path / "old.jpg", tmp_path / "new.jpg"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    month_ago = (START - dt.timedelta(days=31)).timestamp()
    os.utime(old, (month_ago, month_ago))
    os.utime(new, (START.timestamp(), START.timestamp()))
    assert prune_images(tmp_path, 30, START) == 1
    assert not old.exists() and new.exists()
    assert prune_images(tmp_path / "missing", 30, START) == 0


def test_old_checkpoints_are_deleted_and_the_state_survives(tmp_path: Path) -> None:
    path = tmp_path / "pipeline.sqlite"
    calendar = InMemoryCalendarBackend()
    with sqlite_checkpointer(path) as saver:
        pipeline = Pipeline(
            extractor(), calendar, PipelineConfig(rules=RULES), saver, run_ids=iter("abcd").__next__
        )
        from tests.extract_helpers import TODAY, tiny_image

        for seed in range(3):
            pipeline.read(tiny_image(seed), TODAY)
        written = pipeline.state()["last_written"]
        removed = prune_checkpoints(saver.conn, keep_last=3)
        assert removed > 0
        assert saver.conn.execute("SELECT count(*) FROM checkpoints").fetchone()[0] == 3
        assert pipeline.state()["last_written"] == written
        assert pipeline.read(tiny_image(9), TODAY).outcome is Outcome.NO_CHANGE


@pytest.mark.parametrize("keep", [1, 50])
def test_prune_on_an_empty_database(tmp_path: Path, keep: int) -> None:
    with sqlite_checkpointer(tmp_path / "p.sqlite") as saver:
        assert prune_checkpoints(saver.conn, keep_last=keep) == 0


def test_the_heartbeat_carries_the_health_state(tmp_path: Path) -> None:
    loop, _, _ = make_loop([FIRST])
    loop.heartbeat = Heartbeat(tmp_path / "heartbeat.json", None, interval=0.0)
    for _ in range(3):
        loop.health.failure("camera: gone")
    loop._write_status()
    assert loop.heartbeat.state == "down"


class BigFrames:
    """Still frames from a 1600x1200 camera, a dark grid line drawn so the board isn't blank."""

    def __init__(self, count: int) -> None:
        self.count = count

    def frames(self) -> Iterator[Frame]:
        image = np.full((1200, 1600, 3), 230, dtype=np.uint8)
        image[600:604, 100:1500] = 20
        for i in range(self.count):
            yield Frame(image=image.copy(), timestamp=float(i), index=i)


def test_claude_gets_the_board_at_camera_resolution_not_the_detector_copy() -> None:
    """The detector works on a 640-px copy; reading that copy lost detail on dense boards."""
    from wbcal.vision.board import BoardRegion
    from wbcal.vision.detector import WORK_WIDTH, ChangeDetector, DetectorParams

    clock = Clock()
    pipeline = Pipeline(
        extractor("good", clock),
        InMemoryCalendarBackend(),
        PipelineConfig(rules=RULES, confirm_deletes_above=2),
        InMemorySaver(),
    )
    params = DetectorParams(pixel_threshold=25, min_changed_area=0.001, stable_seconds=2)
    loop = LiveLoop(
        lambda: BigFrames(6),
        lambda frame: ChangeDetector(params, BoardRegion.from_crop((100, 100, 1400, 1000))),
        pipeline,
        HealthMonitor(InMemoryCalendarBackend(), clock),
        LoopConfig(daily_read_time=None, reconnect_seconds=0),
        clock=clock,
        sleep=lambda s: None,
    )
    stats = loop.run()
    assert stats.reads == 1
    transport = pipeline.extractor.transport  # type: ignore[attr-defined]
    image = transport.requests[0].image
    assert image.width > WORK_WIDTH
    assert (image.width, image.height) == (1400, 1000)
