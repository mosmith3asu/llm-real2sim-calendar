"""The LangGraph pipeline: routing, failures, the guard, checkpoints and crash recovery."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from tests.extract_helpers import (
    CONFIG,
    FAST,
    RULES,
    STRONG,
    TODAY,
    good_reading,
    mostly_uncertain,
    tiny_image,
)
from wbcal.budget import BudgetLedger, Limits
from wbcal.calendar import CalendarEvent, EventFields, InMemoryCalendarBackend
from wbcal.config import EscalationStrategy
from wbcal.contract import WhiteboardReading
from wbcal.extract import ClaudeExtractor
from wbcal.extract.fakes import GroundTruthExtractor, ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest
from wbcal.pipeline import Outcome, Pipeline, PipelineConfig, sqlite_checkpointer
from wbcal.pipeline.graph import GUARD_ESCALATION_REASON

NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)


def claude(
    fast: WhiteboardReading | str, strong: WhiteboardReading | str | None = None
) -> ClaudeExtractor:
    def respond(request: ClaudeRequest) -> object:
        answer = strong if request.model == STRONG and strong is not None else fast
        if answer == "refuse":
            return fake_message("", model=request.model, stop_reason="refusal")
        return fake_message(answer, model=request.model)

    return ClaudeExtractor(ScriptedTransport(respond), CONFIG, RULES, clock=lambda: NOW)  # type: ignore[arg-type]


def pipeline(extractor: object, calendar: object, saver: object = None, **kw: object) -> Pipeline:
    config = PipelineConfig(rules=RULES, **kw)  # type: ignore[arg-type]
    return Pipeline(extractor, calendar, config, saver or InMemorySaver())  # type: ignore[arg-type]


def empty(r: WhiteboardReading) -> WhiteboardReading:
    return r.model_copy(update={"events": []})


def test_graph_has_the_planned_nodes_and_edges() -> None:
    graph = pipeline(claude(good_reading()), InMemoryCalendarBackend()).graph.get_graph()
    assert set(graph.nodes) >= {"extract", "plan", "escalate", "guard", "apply", "record"}
    edges = {(e.source, e.target) for e in graph.edges}
    assert {
        ("extract", "plan"),
        ("extract", "record"),
        ("plan", "escalate"),
        ("escalate", "plan"),
        ("plan", "guard"),
        ("guard", "apply"),
        ("guard", "record"),
        ("apply", "record"),
    } <= edges


def test_a_clean_read_is_applied_then_is_a_no_op() -> None:
    calendar = InMemoryCalendarBackend()
    p = pipeline(claude(good_reading()), calendar)
    first = p.read(tiny_image(1), TODAY)
    assert first.outcome is Outcome.APPLIED
    assert first.plan is not None and first.plan["creates"] == 5
    assert first.applied == {"created": 5, "updated": 0, "deleted": 0, "missing": 0}
    assert (first.tier, first.model, first.calls) == ("fast", FAST, 1)
    assert len(calendar.events) == 5
    assert len(p.state()["last_written"]) == 5

    second = p.read(tiny_image(2), TODAY)
    assert second.outcome is Outcome.NO_CHANGE
    assert len(calendar.events) == 5


def test_a_failed_read_leaves_the_calendar_alone() -> None:
    calendar = InMemoryCalendarBackend()
    p = pipeline(claude(good_reading()), calendar)
    p.read(tiny_image(1), TODAY)
    p.extractor = claude("refuse")
    result = p.read(tiny_image(2), TODAY)
    assert result.outcome is Outcome.FAILED
    assert "declined" in (result.error or "")
    assert result.plan is None
    assert len(calendar.events) == 5


def test_budget_exhaustion_is_a_failed_run() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=0.0))
    extractor = ClaudeExtractor(
        ScriptedTransport({FAST: fake_message(good_reading())}),
        CONFIG,
        RULES,
        ledger=ledger,
        clock=lambda: NOW,
    )
    result = pipeline(extractor, InMemoryCalendarBackend()).read(tiny_image(), TODAY)
    assert result.outcome is Outcome.FAILED
    assert "budget" in (result.error or "").lower()


def test_guard_trip_escalates_and_the_strong_reading_wins() -> None:
    calendar = InMemoryCalendarBackend()
    p = pipeline(claude(good_reading()), calendar, confirm_deletes_above=2)
    p.read(tiny_image(1), TODAY)
    p.extractor = claude(empty(good_reading()), strong=good_reading())
    result = p.read(tiny_image(2), TODAY)
    assert result.outcome is Outcome.NO_CHANGE
    assert result.escalation_reasons == (GUARD_ESCALATION_REASON,)
    assert (result.tier, result.calls) == ("strong", 2)


def test_guard_trip_after_an_effort_escalation_still_gets_a_strong_read() -> None:
    """A boosted (fast model, higher effort) reading was never a whole-board strong read."""

    def respond(request: ClaudeRequest) -> object:
        if request.model == STRONG:
            return fake_message(good_reading(), model=STRONG)
        if request.effort == "high":
            return fake_message(empty(good_reading()))
        return fake_message(mostly_uncertain(good_reading()))

    config = replace(CONFIG, escalation=EscalationStrategy.EFFORT)
    calendar = InMemoryCalendarBackend()
    p = pipeline(claude(good_reading()), calendar, confirm_deletes_above=2)
    p.read(tiny_image(1), TODAY)
    p.extractor = ClaudeExtractor(ScriptedTransport(respond), config, RULES, clock=lambda: NOW)  # type: ignore[arg-type]
    result = p.read(tiny_image(2), TODAY)
    assert result.outcome is Outcome.NO_CHANGE
    assert result.escalation_reasons[-1] == GUARD_ESCALATION_REASON
    assert (result.tier, result.calls) == ("strong", 3)
    assert len(calendar.events) == 5


def test_held_plan_without_an_escalating_extractor() -> None:
    calendar = InMemoryCalendarBackend()
    p = pipeline(GroundTruthExtractor(good_reading(), RULES), calendar)
    p.read(tiny_image(1), TODAY)
    p.extractor = GroundTruthExtractor(empty(good_reading()), RULES)
    held = p.read(tiny_image(2), TODAY)
    assert held.outcome is Outcome.HELD
    assert not held.escalated
    assert p.state()["pending"] is not None
    assert len(calendar.events) == 5
    confirmed = p.read(tiny_image(3), TODAY)
    assert confirmed.outcome is Outcome.APPLIED
    assert calendar.events == []
    assert p.state()["pending"] is None


def test_a_failed_escalation_keeps_the_fast_reading_and_holds() -> None:
    calendar = InMemoryCalendarBackend()
    p = pipeline(claude(good_reading()), calendar)
    p.read(tiny_image(1), TODAY)
    p.extractor = claude(empty(good_reading()), strong="refuse")
    result = p.read(tiny_image(2), TODAY)
    assert result.outcome is Outcome.HELD
    assert result.tier == "fast"
    assert result.calls == 2
    assert len(calendar.events) == 5


class FlakyCalendar(InMemoryCalendarBackend):
    """Loses power after ``fail_after`` creates."""

    def __init__(self, fail_after: int) -> None:
        super().__init__()
        self.fail_after = fail_after

    def create_event(self, fields: EventFields, private: Mapping[str, str]) -> CalendarEvent:
        if self.fail_after == 0:
            raise ConnectionError("power cut")
        self.fail_after -= 1
        return super().create_event(fields, private)


def test_an_interrupted_run_resumes_from_the_sqlite_checkpoint(tmp_path: Path) -> None:
    db, images, history = tmp_path / "state.sqlite", tmp_path / "images", tmp_path / "h.jsonl"
    calendar = FlakyCalendar(fail_after=2)
    with sqlite_checkpointer(db) as saver:
        p = pipeline(claude(good_reading()), calendar, saver, images_dir=images)
        with pytest.raises(ConnectionError):
            p.read(tiny_image(1), TODAY)
    assert len(calendar.events) == 2

    # The Pi restarts: a new process, the same SQLite file. No new Claude call is needed.
    calendar.fail_after = 99
    with sqlite_checkpointer(db) as saver:
        restarted = claude("refuse")
        p = pipeline(restarted, calendar, saver, images_dir=images, history_path=history)
        result = p.resume()
        assert result is not None
        assert result.resumed
        assert result.outcome is Outcome.APPLIED
        assert p.resume() is None
    assert sorted(e.fields.title for e in calendar.events) == sorted(
        e.title for e in good_reading().events
    )
    assert [json.loads(line)["outcome"] for line in history.read_text().splitlines()] == ["applied"]


def test_a_held_plan_survives_a_restart(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite"
    calendar = InMemoryCalendarBackend()
    with sqlite_checkpointer(db) as saver:
        p = pipeline(GroundTruthExtractor(good_reading(), RULES), calendar, saver)
        p.read(tiny_image(1), TODAY)
        p.extractor = GroundTruthExtractor(empty(good_reading()), RULES)
        assert p.read(tiny_image(2), TODAY).outcome is Outcome.HELD
    with sqlite_checkpointer(db) as saver:
        p = pipeline(GroundTruthExtractor(empty(good_reading()), RULES), calendar, saver)
        assert p.read(tiny_image(3), TODAY).outcome is Outcome.APPLIED
    assert calendar.events == []


def test_photos_are_stored_once_by_hash(tmp_path: Path) -> None:
    folder = tmp_path / "images"
    p = pipeline(claude(good_reading()), InMemoryCalendarBackend(), images_dir=folder)
    image = tiny_image(4)
    p.read(image, TODAY)
    p.read(image, TODAY)
    assert [f.name for f in folder.iterdir()] == [f"{image.sha256}.jpg"]


def test_run_ids_are_bound_per_run() -> None:
    ids = iter(["run-a", "run-b"])
    p = Pipeline(
        claude(good_reading()),
        InMemoryCalendarBackend(),
        PipelineConfig(rules=RULES),
        InMemorySaver(),
        run_ids=lambda: next(ids),
    )
    assert p.read(tiny_image(1), TODAY).run_id == "run-a"
    assert p.read(tiny_image(2), TODAY).run_id == "run-b"
    assert "run-b" in (p.state().get("run_id") or "")


def test_escalation_is_not_blocked_by_the_call_gap() -> None:
    """Regression: with WBCAL_MIN_SECONDS_BETWEEN_CALLS set, the strong re-read inside one
    reading came seconds after the fast read and was refused by the pacing check, so live
    escalation (M2) could never happen. Pacing now applies between readings only."""
    ledger = BudgetLedger(
        None, Limits(monthly_budget_usd=10, min_seconds_between_calls=120, max_calls_per_day=50)
    )

    def respond(request: ClaudeRequest) -> object:
        answer = good_reading() if request.model == STRONG else mostly_uncertain(good_reading())
        return fake_message(answer, model=request.model)

    extractor = ClaudeExtractor(
        ScriptedTransport(respond),  # type: ignore[arg-type]
        CONFIG,
        RULES,
        ledger=ledger,
        clock=lambda: NOW,
    )
    result = pipeline(extractor, InMemoryCalendarBackend()).read(tiny_image(), TODAY)
    assert result.outcome is Outcome.APPLIED
    assert (result.tier, result.calls) == ("strong", 2)
