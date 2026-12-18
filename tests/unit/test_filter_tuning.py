"""Choosing image filters for the fast tier: objective, guards, query cap and cost estimate."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import REPO_ROOT
from tests.extract_helpers import (
    CONFIG,
    FAST,
    RULES,
    TODAY,
    good_reading,
    tiny_image,
    write_test_case,
)
from wbcal.budget import BudgetLedger, LedgerEntry, Limits, Purpose, TokenUsage, cost_of
from wbcal.contract import Legibility, WhiteboardReading
from wbcal.extract import ClaudeExtractor, TierMode
from wbcal.extract.claude import ESTIMATE_USAGE
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.filter_tuning import (
    SEARCH_SPACE,
    CandidateResult,
    FastTierReader,
    PhotoRead,
    QueryBudgetSpentError,
    QueryCapTransport,
    TuningOptions,
    TuningPhoto,
    candidates_per_pass,
    eligible,
    estimate_query_cost,
    tune_filters,
)
from wbcal.extract.request import ClaudeRequest
from wbcal.vision.filters import ImageFilters

pytestmark = pytest.mark.unit

NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)


def photos(n: int = 2) -> list[TuningPhoto]:
    rng = np.random.default_rng(1)
    return [
        TuningPhoto(f"p{i}.jpg", rng.integers(0, 255, (40, 60, 3), dtype=np.uint8), TODAY)
        for i in range(n)
    ]


Score = tuple[int, int]
"""(tagged, events) for one photo."""


@dataclass
class FakeReader:
    """Scores each filter setting with ``score(filters)``; one query per photo read."""

    score: dict[str, Score] = field(default_factory=dict)
    budget: int = 100
    used: int = 0
    refused: int = 0
    default: Score = (3, 10)

    @property
    def remaining(self) -> int:
        return self.budget - self.used

    @property
    def refusals(self) -> int:
        return self.refused

    def read(self, photo: TuningPhoto, filters: ImageFilters) -> PhotoRead:
        if self.used >= self.budget:
            self.refused += 1
            return PhotoRead(photo.name, error="budget")
        self.used += 1
        tagged, events = self.score.get(filters.describe(), self.default)
        return PhotoRead(photo.name, tagged=tagged, events=events, cost_usd=0.001)


def test_the_baseline_is_read_first_and_kept_when_nothing_helps() -> None:
    reader = FakeReader()
    result = tune_filters(photos(), reader)
    assert result.tried[0].filters.is_identity
    assert result.chosen.is_identity
    assert result.stopped_because == "a full pass found nothing better"
    assert len(result.tried) == 1 + candidates_per_pass()
    assert result.queries_used == reader.used == 2 * (1 + candidates_per_pass())


def test_a_filter_that_removes_tags_is_kept_and_built_on() -> None:
    reader = FakeReader(
        score={
            "flatten_background=4": (1, 10),
            "flatten_background=4, white_balance=on": (0, 10),
        }
    )
    result = tune_filters(photos(1), reader)
    assert result.chosen == ImageFilters(flatten_background=4.0, white_balance=True)
    assert result.best is not None and result.best.tagged == 0
    assert result.baseline is not None and result.baseline.tagged == 3
    assert result.stopped_because == "no tagged events are left"


def test_a_filter_that_hides_writing_is_not_chosen() -> None:
    # Fewer tags only because most events disappeared: fails the min_event_ratio guard.
    reader = FakeReader(score={"clahe=3": (0, 4)})
    result = tune_filters(photos(1), reader)
    assert result.chosen.is_identity


def test_ties_prefer_more_events_then_fewer_filters() -> None:
    reader = FakeReader(score={"sharpen=0.6": (3, 11)})
    assert tune_filters(photos(1), reader).chosen == ImageFilters(sharpen=0.6)


def test_min_gain_ignores_a_one_tag_wobble() -> None:
    reader = FakeReader(score={"gamma=1.4": (2, 10)})
    assert tune_filters(photos(1), reader, TuningOptions(min_gain=2)).chosen.is_identity
    assert tune_filters(photos(1), FakeReader(score={"gamma=1.4": (2, 10)})).chosen == (
        ImageFilters(gamma=1.4)
    )


def test_the_query_budget_is_never_exceeded() -> None:
    reader = FakeReader(budget=7)
    result = tune_filters(photos(3), reader)
    assert reader.used <= 7
    assert result.stopped_because == "the query budget ran out"
    assert len(result.tried) == 2  # 3 + 3 queries; a third setting would need 9


def test_a_budget_below_one_read_per_photo_reads_nothing() -> None:
    reader = FakeReader(budget=2)
    result = tune_filters(photos(3), reader)
    assert reader.used == 0
    assert result.baseline is None
    assert "smaller than one read per photo" in result.stopped_because


def test_a_candidate_cut_short_by_the_budget_is_never_chosen() -> None:
    baseline = CandidateResult(ImageFilters(), (PhotoRead("a", tagged=3, events=10),))
    cut = CandidateResult(
        ImageFilters(clahe=3.0), (PhotoRead("a", tagged=0, events=10),), complete=False
    )
    assert not eligible(cut, baseline, TuningOptions())


def test_a_misaligned_reading_is_not_a_win() -> None:
    baseline = CandidateResult(ImageFilters(), (PhotoRead("a", tagged=3, events=10),))
    worse = CandidateResult(
        ImageFilters(clahe=3.0), (PhotoRead("a", tagged=0, events=10, alignment_ok=False),)
    )
    assert not eligible(worse, baseline, TuningOptions())


def test_search_space_values_are_valid_filter_settings() -> None:
    for name, values in SEARCH_SPACE:
        for value in values:
            assert not ImageFilters.model_validate({name: value}).is_identity


# ---------------------------------------------------------------- with the real extractor


def uncertain(reading: WhiteboardReading, count: int) -> WhiteboardReading:
    events = [
        e.model_copy(update={"legibility": Legibility.UNCERTAIN}) if i < count else e
        for i, e in enumerate(reading.events)
    ]
    return reading.model_copy(update={"events": events})


def test_tuning_reads_with_the_fast_tier_only_and_stops_at_the_cap() -> None:
    def respond(request: ClaudeRequest) -> object:
        # Plenty of [?] tags without white balance: in tiered mode this would escalate.
        tags = 0 if "white_balance=on" in request.image.filters else 3
        return fake_message(uncertain(good_reading(), tags), model=request.model)

    scripted = ScriptedTransport(respond)  # type: ignore[arg-type]
    cap = QueryCapTransport(scripted, max_queries=10)
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=10))
    extractor = ClaudeExtractor(
        cap, CONFIG, RULES, ledger=ledger, purpose=Purpose.TUNE, mode=TierMode.FAST_ONLY,
        clock=lambda: NOW,
    )  # fmt: skip
    result = tune_filters(photos(2), FastTierReader(extractor, cap), queries_used=lambda: cap.used)
    assert {r.model for r in scripted.requests} == {FAST}
    assert len(scripted.requests) == cap.used <= 10
    assert result.chosen.white_balance
    assert result.baseline is not None and result.baseline.tagged == 6
    assert result.best is not None and result.best.tagged == 0
    assert {e.purpose for e in ledger.entries} == {Purpose.TUNE}


def test_the_reader_refuses_a_tiered_extractor() -> None:
    extractor = ClaudeExtractor(ScriptedTransport({}), CONFIG, RULES)
    with pytest.raises(ValueError, match="fast tier only"):
        FastTierReader(extractor, QueryCapTransport(ScriptedTransport({}), 1))


def test_the_cap_transport_refuses_past_its_limit() -> None:
    scripted = ScriptedTransport(lambda r: fake_message(good_reading()))
    cap = QueryCapTransport(scripted, max_queries=1)
    extractor = ClaudeExtractor(cap, CONFIG, RULES, mode=TierMode.FAST_ONLY)
    extractor.extract(tiny_image(0), TODAY)
    with pytest.raises(QueryBudgetSpentError):
        extractor.extract(tiny_image(1), TODAY)
    assert (cap.used, cap.refused, len(scripted.requests)) == (1, 1, 1)


# ---------------------------------------------------------------- cost estimate


def entry(model: str, input_tokens: int, output_tokens: int) -> LedgerEntry:
    return LedgerEntry(NOW, model, Purpose.LIVE, 0.0, input_tokens, output_tokens, 0, 0)


def test_the_estimate_prefers_this_machines_own_calls() -> None:
    entries = [entry(FAST, 2_000, 4_000), entry(FAST, 4_000, 4_000), entry("other", 1, 1)]
    estimate = estimate_query_cost(FAST, ledger_entries=entries)
    expected = cost_of(TokenUsage(2_000, 4_000), FAST) + cost_of(TokenUsage(4_000, 4_000), FAST)
    assert estimate.usd_per_query == pytest.approx(expected / 2)
    assert "2 earlier calls" in estimate.source


def test_the_estimate_falls_back_to_recorded_reads_then_a_fixed_guess(tmp_path: Path) -> None:
    record = {
        "request": {"model": FAST},
        "response": {"usage": {"input_tokens": 1_000, "output_tokens": 4_000}},
    }
    (tmp_path / "a.json").write_text(json.dumps(record), encoding="utf-8")
    (tmp_path / "b.json").write_text("{broken", encoding="utf-8")
    recorded = estimate_query_cost(FAST, fixtures=tmp_path)
    assert recorded.usd_per_query == pytest.approx(cost_of(TokenUsage(1_000, 4_000), FAST))
    assert "1 recorded" in recorded.source
    guess = estimate_query_cost(FAST, fixtures=tmp_path / "missing")
    assert guess.usd_per_query == pytest.approx(cost_of(ESTIMATE_USAGE, FAST))


def test_the_checked_in_recordings_give_a_haiku_estimate() -> None:
    estimate = estimate_query_cost(FAST, fixtures=REPO_ROOT / "tests/data/recorded/extract_v2")
    assert "recorded eval reads" in estimate.source
    assert 0.0005 < estimate.usd_per_query < 0.02


# ---------------------------------------------------------------- tuning against a test case


@dataclass
class TruthReader(FakeReader):
    """Like FakeReader, plus ``(extra, missed)`` against the truth per filter setting."""

    wrong: dict[str, tuple[int, int]] = field(default_factory=dict)

    def read(self, photo: TuningPhoto, filters: ImageFilters) -> PhotoRead:
        read = super().read(photo, filters)
        extra, missed = self.wrong.get(filters.describe(), (1, 2))
        return PhotoRead(
            read.photo,
            tagged=read.tagged,
            events=read.events,
            cost_usd=read.cost_usd,
            error=read.error,
            correct=10 - missed,
            extra=extra,
            missed=missed,
        )


def truth_photos(tmp_path: Path, n: int = 1) -> list[TuningPhoto]:
    from wbcal.evals.cases import load_cases

    case = load_cases([write_test_case(tmp_path / "tc", good_reading())], RULES)[0]
    return [TuningPhoto(f"p{i}", p.image, TODAY, truth=case) for i, p in enumerate(photos(n))]


ACCURACY = TuningOptions(objective="accuracy")


def test_accuracy_tuning_keeps_the_filter_with_fewest_errors_not_fewest_tags(
    tmp_path: Path,
) -> None:
    # CLAHE removes every tag but hides events; sharpening keeps the tags but reads more right.
    reader = TruthReader(
        score={"clahe=1.5": (0, 4), "sharpen=0.6": (3, 10)},
        wrong={"clahe=1.5": (0, 6), "sharpen=0.6": (0, 0)},
    )
    result = tune_filters(truth_photos(tmp_path), reader, ACCURACY)
    assert result.best is not None and result.best.filters.sharpen == 0.6
    assert result.best.errors_vs_truth == 0 and result.best.f1 == 1.0
    assert result.stopped_because == "the reading matches the truth exactly"
    summary = result.summary()
    assert summary["baseline_errors"] == 3 and summary["best_errors"] == 0
    assert "truth" in summary["objective"]


def test_accuracy_ties_go_to_fewer_tags(tmp_path: Path) -> None:
    reader = TruthReader(score={"white_balance=on": (1, 10)})
    result = tune_filters(truth_photos(tmp_path), reader, ACCURACY)
    assert result.best is not None and result.best.filters.white_balance


def test_accuracy_tuning_needs_truth_for_every_photo() -> None:
    with pytest.raises(ValueError, match="ground truth"):
        tune_filters(photos(1), FakeReader(), ACCURACY)


def test_the_reader_scores_a_photo_against_its_truth(tmp_path: Path) -> None:
    missing_one = good_reading().model_copy(update={"events": good_reading().events[:-1]})
    scripted = ScriptedTransport(lambda r: fake_message(missing_one))
    cap = QueryCapTransport(scripted, 5)
    extractor = ClaudeExtractor(cap, CONFIG, RULES, mode=TierMode.FAST_ONLY)
    read = FastTierReader(extractor, cap).read(truth_photos(tmp_path)[0], ImageFilters())
    assert (read.correct, read.extra, read.missed) == (4, 0, 1)
