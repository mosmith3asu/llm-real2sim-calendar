"""``wbcal filters``: the tuning prompt, the saved file and the offline helpers."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from tests.extract_helpers import good_reading
from wbcal.cli import app
from wbcal.contract import Legibility
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest
from wbcal.vision.filters import ImageFilters, load_filters, save_filters

runner = CliRunner()


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    rng = np.random.default_rng(3)
    path = tmp_path / "board.jpg"
    cv2.imwrite(str(path), rng.integers(100, 255, (90, 120, 3), dtype=np.uint8))
    return path


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> ScriptedTransport:
    """A fake Claude: three [?] events unless the image was sharpened."""

    def respond(request: ClaudeRequest) -> object:
        tags = 0 if "sharpen" in request.image.filters else 3
        events = [
            e.model_copy(update={"legibility": Legibility.UNCERTAIN}) if i < tags else e
            for i, e in enumerate(good_reading().events)
        ]
        reading = good_reading().model_copy(update={"events": events})
        return fake_message(reading, model=request.model, input_tokens=1_000, output_tokens=2_000)

    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setattr("wbcal.cli_filters._anthropic_transport", lambda settings: transport)
    return transport


def test_tune_shows_the_cost_and_asks_for_a_query_cap(
    photo: Path, scripted: ScriptedTransport
) -> None:
    result = runner.invoke(
        app, ["filters", "tune", str(photo), "--today", "2026-11-05"], input="8\n"
    )
    assert result.exit_code == 0, result.output
    assert "Estimated cost per Claude query: $" in result.output
    assert "Max number of Claude queries" in result.output
    assert "fast tier only: claude-haiku-5-5" in result.output
    assert 0 < len(scripted.requests) <= 8
    assert {r.model for r in scripted.requests} == {"claude-haiku-5-5"}
    saved = Path("data/runtime/image_filters.json")
    assert load_filters(saved).sharpen > 0
    tuning = json.loads(saved.read_text(encoding="utf-8"))["tuning"]
    assert tuning["baseline_tagged"] == 3 and tuning["best_tagged"] == 0
    assert tuning["queries_used"] == len(scripted.requests)
    assert tuning["max_queries"] == 8


def test_answering_zero_cancels_without_a_call(photo: Path, scripted: ScriptedTransport) -> None:
    result = runner.invoke(app, ["filters", "tune", str(photo)], input="0\n")
    assert result.exit_code == 0, result.output
    assert "nothing was spent" in result.output
    assert scripted.requests == []
    assert not Path("data/runtime/image_filters.json").exists()


def test_a_cap_below_one_read_per_photo_is_refused(
    photo: Path, tmp_path: Path, scripted: ScriptedTransport
) -> None:
    second = tmp_path / "second.png"
    second.write_bytes(photo.read_bytes())
    result = runner.invoke(app, ["filters", "tune", str(photo), str(second), "--max-queries", "1"])
    assert result.exit_code == 2
    assert "at least 2 queries" in result.output
    assert scripted.requests == []


def test_tune_needs_claude_credentials(photo: Path) -> None:
    result = runner.invoke(app, ["filters", "tune", str(photo), "--max-queries", "5"])
    assert result.exit_code == 2
    assert "ant auth login" in result.output


def test_show_without_a_file_says_filters_are_off() -> None:
    result = runner.invoke(app, ["filters", "show"])
    assert result.exit_code == 0
    assert "sent as captured" in result.output


def test_show_prints_the_saved_filters(tmp_path: Path) -> None:
    save_filters(
        Path("data/runtime/image_filters.json"),
        ImageFilters(clahe=1.5),
        {"photos": ["a.jpg"], "model": "claude-haiku-5-5", "baseline_tagged": 4,
         "best_tagged": 1, "queries_used": 9, "cost_usd": 0.02},
    )  # fmt: skip
    result = runner.invoke(app, ["filters", "show"])
    assert result.exit_code == 0, result.output
    assert "clahe=1.5" in result.output
    assert "4 tagged without filters, 1 with" in result.output


def test_preview_writes_the_image_claude_would_get(photo: Path, tmp_path: Path) -> None:
    filters_file = save_filters(tmp_path / "f.json", ImageFilters(white_balance=True))
    out = tmp_path / "out" / "filtered.jpg"
    result = runner.invoke(
        app, ["filters", "preview", str(photo), "--out", str(out), "--filters", str(filters_file)]
    )
    assert result.exit_code == 0, result.output
    assert "white_balance=on" in result.output
    assert out.read_bytes()[:2] == b"\xff\xd8"


def test_a_broken_filter_file_stops_extract_before_any_call(
    photo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    path = Path("data/runtime/image_filters.json")
    path.parent.mkdir(parents=True)
    path.write_text("{oops", encoding="utf-8")
    result = runner.invoke(app, ["extract", str(photo)])
    assert result.exit_code == 2
    assert "not a usable image filter file" in result.output


def test_tune_against_a_test_case_scores_accuracy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.extract_helpers import write_test_case

    case = write_test_case(tmp_path / "test_case_x", good_reading())

    def respond(request: ClaudeRequest) -> object:
        events = good_reading().events
        reading = good_reading().model_copy(
            update={"events": events if "sharpen" in request.image.filters else events[:-1]}
        )
        return fake_message(reading, model=request.model, input_tokens=1_000, output_tokens=2_000)

    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setattr("wbcal.cli_filters._anthropic_transport", lambda settings: transport)
    result = runner.invoke(
        app, ["filters", "tune", "--test-case", str(case), "--max-queries", "20"]
    )
    assert result.exit_code == 0, result.output
    assert "Objective: accuracy against 1 test case(s) (5 labelled events)" in result.output
    assert "F1 0.889 (4 right, 1 wrong)" in result.output
    assert "Best: sharpen" in result.output
    tuning = json.loads(Path("data/runtime/image_filters.json").read_text(encoding="utf-8"))[
        "tuning"
    ]
    assert tuning["baseline_errors"] == 1 and tuning["best_errors"] == 0
    assert tuning["best_f1"] == 1.0


def test_tune_needs_photos_or_a_test_case_but_not_both(photo: Path) -> None:
    neither = runner.invoke(app, ["filters", "tune", "--max-queries", "5"])
    both = runner.invoke(
        app, ["filters", "tune", str(photo), "--test-case", str(photo.parent), "--max-queries", "5"]
    )
    assert neither.exit_code == 2 and both.exit_code == 2
    assert "not both or neither" in neither.output
