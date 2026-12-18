"""The live loop behind ``wbcal run``: camera -> change detector -> pipeline -> calendar.

For every frame the change detector decides whether the board changed (spec C1). A change, the
daily read (C2) or the confirmation of a held plan (S5) queues a **reading** of the board, which
is sent through the sync pipeline as soon as the pacing limits allow (C3):

- The board image for a queued reading is refreshed with each later still, unobstructed frame,
  so the photo that is finally read is the newest one.
- At most one reading starts per ``WBCAL_MIN_SECONDS_BETWEEN_CALLS`` and none past
  ``WBCAL_MAX_CALLS_PER_DAY``. The calls inside one reading (alignment re-ask, escalation to the
  strong tier) are not spaced out, so escalation works (spec M2).
- A reading that fails is retried at most ``MAX_ATTEMPTS`` times in all, then dropped until the
  next change or daily read, so a stubborn failure can't drain the budget.
- Failures are counted by :class:`~wbcal.live.health.HealthMonitor`, which shows the
  ``[!] Whiteboard sync is down`` event (O1).
- Once a day old photos and checkpoints are deleted (O2).
- An optional :class:`~wbcal.live.service.Heartbeat` sees every frame and reading, for
  ``wbcal health``, the systemd watchdog and ``wbcal report`` (Phase 6).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from wbcal.budget import BudgetExceededError, BudgetLedger, CallLimitError, Purpose
from wbcal.calendar.base import CalendarError
from wbcal.extract.image import prepare_image
from wbcal.live.health import HealthMonitor
from wbcal.live.service import Heartbeat
from wbcal.live.status import LoopStatus, now_iso, write_status
from wbcal.log import get_logger
from wbcal.pipeline.graph import Pipeline
from wbcal.pipeline.state import Outcome, RunResult
from wbcal.vision.detector import ChangeDetector, Reason
from wbcal.vision.filters import ImageFilters
from wbcal.vision.frames import Frame, FrameSource, FrameSourceError, ImageArray

log = get_logger(__name__)

MAX_ATTEMPTS = 3
"""Tries per queued reading before it is dropped (the first try plus two retries)."""
PACING_RECHECK = dt.timedelta(seconds=1)
BUDGET_RECHECK = dt.timedelta(minutes=15)
RETRY_AFTER_ERROR = dt.timedelta(seconds=60)


class Trigger(StrEnum):
    """Why a reading was made."""

    CHANGE = "change"
    DAILY = "daily"
    CONFIRM = "confirm"
    """A second reading to confirm a plan held by the mass-delete guard (S5)."""


@dataclass
class _Queued:
    frame: ImageArray
    """The camera frame at full resolution; the board is cut from it when the reading starts."""
    trigger: Trigger
    attempts: int = 0


@dataclass(frozen=True)
class LoopConfig:
    daily_read_time: dt.time | None = dt.time(12, 0)
    keep_images_days: int = 30
    reconnect_seconds: float = 30.0
    """Wait before reopening a camera that stopped (spec O1 counts each failed open)."""
    image_filters: ImageFilters = field(default_factory=ImageFilters)
    """Tuned image filters applied before every read (``wbcal filters tune``); off by default."""


@dataclass
class LoopStats:
    frames: int = 0
    detections: int = 0
    """Frames on which the change detector fired."""
    reads: int = 0
    results: list[tuple[Trigger, RunResult]] = field(default_factory=list)


ResultHook = Callable[[Trigger, RunResult], None]


class LiveLoop:
    """Runs until the frame source ends (a file) or forever (a camera)."""

    def __init__(
        self,
        source_factory: Callable[[], FrameSource],
        detector_factory: Callable[[Frame], ChangeDetector],
        pipeline: Pipeline,
        health: HealthMonitor,
        config: LoopConfig,
        *,
        ledger: BudgetLedger | None = None,
        clock: Callable[[], dt.datetime],
        sleep: Callable[[float], None],
        status_path: Path | None = None,
        status: LoopStatus | None = None,
        maintenance: Callable[[dt.datetime], None] | None = None,
        on_result: ResultHook | None = None,
        heartbeat: Heartbeat | None = None,
    ) -> None:
        self.source_factory = source_factory
        self.detector_factory = detector_factory
        self.pipeline = pipeline
        self.health = health
        self.config = config
        self.ledger = ledger
        self.clock = clock
        self.sleep = sleep
        self.status_path = status_path
        self.status = status or LoopStatus(started_at=now_iso(clock()), calendar="")
        self.maintenance = maintenance
        self.on_result = on_result
        self.heartbeat = heartbeat
        self.stats = LoopStats()
        self._detector: ChangeDetector | None = None
        self._queued: _Queued | None = None
        self._not_before: dt.datetime | None = None
        self._daily_done: dt.date | None = None
        self._maintained: dt.date | None = None

    # ------------------------------------------------------------------ public

    def run(self, *, max_reads: int | None = None, max_reconnects: int | None = None) -> LoopStats:
        """Process frames. ``max_reads`` and ``max_reconnects`` bound the loop (tests, --once)."""
        reconnects = 0
        while True:
            try:
                for frame in self.source_factory().frames():
                    self._on_frame(frame)
                    if max_reads is not None and self.stats.reads >= max_reads:
                        return self.stats
                if self._queued is not None:
                    log.warning("source_ended_with_a_queued_reading", trigger=self._queued.trigger)
                return self.stats
            except FrameSourceError as exc:
                self.health.failure(f"camera: {exc}")
                self._write_status()
                reconnects += 1
                if max_reconnects is not None and reconnects > max_reconnects:
                    return self.stats
                self._detector = None
                self.sleep(self.config.reconnect_seconds)

    # ------------------------------------------------------------------ frames

    def _on_frame(self, frame: Frame) -> None:
        self.stats.frames += 1
        if self._detector is None:
            self._detector = self.detector_factory(frame)
        decision = self._detector.update(frame)
        now = self.clock()
        self.stats.detections += decision.fire
        if self.heartbeat is not None:
            self.heartbeat.frame(now, detected=decision.fire)
        self._maintain(now)
        if decision.fire:
            # A change replaces any queued reading: the new photo shows everything.
            self._queued = _Queued(frame.image, Trigger.CHANGE)
            self._not_before = None
        elif decision.reason is Reason.NO_CHANGE:
            if self._queued is not None:
                self._queued.frame = frame.image
            elif self._daily_due(now):
                self._queued = _Queued(frame.image, Trigger.DAILY)
        if self._queued is not None and self._may_read(now):
            self._read(self._queued, now)

    def _daily_due(self, now: dt.datetime) -> bool:
        at = self.config.daily_read_time
        return at is not None and now.time() >= at and self._daily_done != now.date()

    def _may_read(self, now: dt.datetime) -> bool:
        if self._not_before is not None and now < self._not_before:
            return False
        if self.ledger is None:
            return True
        try:
            self.ledger.check(now, Purpose.LIVE, pacing=False)
        except BudgetExceededError as exc:
            self._not_before = now + BUDGET_RECHECK
            self.health.failure(f"Claude budget: {exc}", persistent=True)
            self._write_status()
            return False
        try:
            self.ledger.check_pacing(now)
        except CallLimitError as exc:
            log.debug("reading_waits_for_pacing", reason=str(exc))
            self._not_before = now + PACING_RECHECK
            return False
        return True

    # ------------------------------------------------------------------ reading

    def _read(self, queued: _Queued, now: dt.datetime) -> None:
        queued.attempts += 1
        self.stats.reads += 1
        # The detector works on a small copy; Claude gets the board at the camera's resolution.
        board = queued.frame if self._detector is None else self._detector.full_board(queued.frame)
        image = prepare_image(board, find_board=False, filters=self.config.image_filters)
        log.info(
            "board_read",
            trigger=queued.trigger.value,
            attempt=queued.attempts,
            filters=image.filters or "none",
        )
        try:
            result = self.pipeline.read(image, now.date())
        except CalendarError as exc:
            # The run stays in the checkpoint and is finished by the next read (ADR 0007).
            self._failed(queued, now, f"Google Calendar: {exc}")
            return
        self.stats.results.append((queued.trigger, result))
        self.status.last_read_at = now_iso(now)
        self.status.last_read_trigger = queued.trigger.value
        self.status.last_outcome = result.outcome.value
        self.status.last_summary = result.summary()
        self.status.reads += 1
        if self.on_result is not None:
            self.on_result(queued.trigger, result)
        if self.heartbeat is not None:
            self.heartbeat.reading(now, queued.trigger.value, result)
        if result.outcome is Outcome.FAILED:
            self._failed(queued, now, f"reading failed: {result.error or 'unknown error'}")
            return
        self.health.success()
        if self._daily_after(now):
            self._daily_done = now.date()
        if result.outcome is Outcome.HELD and queued.trigger is not Trigger.CONFIRM:
            # S5: read again (a fresh frame, after the pacing gap) to confirm or drop the plan.
            self._queued = _Queued(queued.frame, Trigger.CONFIRM)
        else:
            self._queued = None
        self._not_before = None
        self._write_status()

    def _daily_after(self, now: dt.datetime) -> bool:
        at = self.config.daily_read_time
        return at is not None and now.time() >= at

    def _failed(self, queued: _Queued, now: dt.datetime, reason: str) -> None:
        self.health.failure(reason)
        if queued.attempts >= MAX_ATTEMPTS:
            log.warning("reading_dropped", trigger=queued.trigger.value, attempts=queued.attempts)
            self._queued = None
            if queued.trigger is Trigger.DAILY:
                self._daily_done = now.date()
        else:
            self._not_before = now + RETRY_AFTER_ERROR
        self._write_status()

    # ------------------------------------------------------------------ housekeeping

    def _maintain(self, now: dt.datetime) -> None:
        if self.maintenance is None or self._maintained == now.date():
            return
        self._maintained = now.date()
        try:
            self.maintenance(now)
        except OSError as exc:  # pragma: no cover - disk trouble shouldn't stop the loop
            log.warning("maintenance_failed", error=str(exc))

    def _write_status(self) -> None:
        h = self.health
        self.status.updated_at = now_iso(self.clock())
        self.status.consecutive_failures = h.consecutive_failures
        self.status.reason = h.reason
        self.status.warning_error = h.last_error
        if h.down:
            self.status.state = "down"
        elif h.consecutive_failures:
            self.status.state = "failing"
        else:
            self.status.state = "ok"
        if self.heartbeat is not None:
            self.heartbeat.state = self.status.state
        if self.status_path is not None:
            write_status(self.status_path, self.status)
