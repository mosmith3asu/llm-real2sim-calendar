"""The model x effort grid (``wbcal eval-grid``) and the checked-in test cases."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.conftest import REPO_ROOT
from tests.extract_helpers import CONFIG, RULES, good_reading, mostly_uncertain, write_test_case
from wbcal.budget import TokenUsage, cost_of
from wbcal.cli import app
from wbcal.config import EscalationStrategy
from wbcal.contract import WhiteboardReading
from wbcal.evals.cases import load_cases
from wbcal.evals.grid import (
    GRID_EFFORTS,
    GRID_MODELS,
    grid_csv,
    render_grid,
    run_grid,
    write_grid,
    write_grid_plots,
)
from wbcal.evals.metrics import title_similarity
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest

HAIKU, SONNET, OPUS = GRID_MODELS
TOKENS = {"input_tokens": 1_000, "output_tokens": 2_000}


def _without_last(r: WhiteboardReading) -> WhiteboardReading:
    return r.model_copy(update={"events": r.events[:-1]})


def respond(request: ClaudeRequest) -> object:
    """Haiku at low effort misses an event, Haiku at medium over-tags (and escalates)."""
    reading = good_reading()
    if request.model == HAIKU and request.effort == "low":
        reading = _without_last(reading)
    elif request.model == HAIKU and request.effort == "medium":
        reading = mostly_uncertain(reading)
    return fake_message(reading, model=request.model, **TOKENS)


@pytest.fixture
def case_dir(tmp_path: Path) -> Path:
    return write_test_case(tmp_path / "test_case_x", good_reading())


def test_by_default_each_pair_is_read_alone_with_no_escalation(case_dir: Path) -> None:
    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    grid = run_grid(load_cases([case_dir], RULES), transport, CONFIG, RULES, repeat=3)
    assert not grid.escalate
    # 9 cells x 3 reads, every one with the cell's own model and effort; nothing else.
    assert len(transport.requests) == 27
    sent = [(r.model, r.effort) for r in transport.requests]
    assert set(sent) == {(m, e) for m in GRID_MODELS for e in GRID_EFFORTS}
    assert {r.sample for r in transport.requests} == {0, 1, 2}
    medium = grid.cell(HAIKU, "medium")
    assert medium is not None and medium.escalated == 0 and len(medium.read_f1s) == 3
    text = render_grid(grid)
    assert "no escalation" in text and "± 0.000" in text


def test_the_spread_between_reads_is_reported(case_dir: Path) -> None:
    def flaky(request: ClaudeRequest) -> object:
        reading = good_reading()
        if request.sample == 1:
            reading = _without_last(reading)
        return fake_message(reading, model=request.model, **TOKENS)

    grid = run_grid(
        load_cases([case_dir], RULES),
        ScriptedTransport(flaky),  # type: ignore[arg-type]
        CONFIG,
        RULES,
        models=[HAIKU],
        efforts=["low"],
        repeat=2,
    )
    cell = grid.cells[0]
    assert cell.read_f1s == [1.0, pytest.approx(8 / 9)]
    assert cell.f1_sd == pytest.approx(0.0786, abs=1e-3)
    assert "| 0.889 / 1.000 |" in render_grid(grid)


def test_with_escalation_every_model_and_effort_is_the_first_read(case_dir: Path) -> None:
    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    cases = load_cases([case_dir], RULES)
    grid = run_grid(cases, transport, CONFIG, RULES, escalate=True)
    assert [(c.model, c.effort) for c in grid.cells] == [
        (m, e) for m in GRID_MODELS for e in GRID_EFFORTS
    ]
    f1 = {(c.model, c.effort): c.totals.f1 for c in grid.cells}
    assert f1[(HAIKU, "low")] == pytest.approx(2 * 4 / (4 + 5))
    assert f1[(HAIKU, "medium")] == 1.0  # escalated to the strong tier, which read it right
    assert f1[(OPUS, "high")] == 1.0
    medium = grid.cell(HAIKU, "medium")
    assert medium is not None and medium.escalated == 1
    assert medium.first_read_totals.f1 == 1.0  # same events, only the tags were wrong
    # Each cell's first read used its own model and effort; escalation used the strong tier.
    sent = {(r.model, r.effort) for r in transport.requests}
    assert sent >= {(m, e) for m in GRID_MODELS for e in GRID_EFFORTS}
    assert (CONFIG.strong.model, CONFIG.strong.effort) in sent


def test_cost_is_per_board_and_includes_the_escalation(case_dir: Path) -> None:
    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    grid = run_grid(load_cases([case_dir], RULES), transport, CONFIG, RULES, escalate=True)
    usage = TokenUsage(**TOKENS)
    low, medium = grid.cell(HAIKU, "low"), grid.cell(HAIKU, "medium")
    sonnet = grid.cell(SONNET, "low")
    assert low is not None and medium is not None and sonnet is not None
    assert low.cost_per_board == pytest.approx(cost_of(usage, HAIKU))
    assert medium.cost_per_board == pytest.approx(cost_of(usage, HAIKU) + cost_of(usage, OPUS))
    assert sonnet.cost_per_board == pytest.approx(cost_of(usage, SONNET))


def test_the_default_strategy_is_model_whatever_the_config_says(case_dir: Path) -> None:
    from dataclasses import replace

    config = replace(CONFIG, escalation=EscalationStrategy.EFFORT)
    grid = run_grid(
        load_cases([case_dir], RULES),
        ScriptedTransport(respond),  # type: ignore[arg-type]
        config,
        RULES,
        escalate=True,
    )
    assert grid.config.escalation is EscalationStrategy.MODEL


def test_the_report_has_two_matrices_and_writes_md_csv_json_and_plots(
    case_dir: Path, tmp_path: Path
) -> None:
    grid = run_grid(load_cases([case_dir], RULES), ScriptedTransport(respond), CONFIG, RULES)  # type: ignore[arg-type]
    text = render_grid(grid)
    assert "### Accuracy" in text and "### Cost per board" in text
    assert "| Haiku 5.5 | 0.889 (4/5) |" in text
    assert grid_csv(grid).count("\n") == 1 + 9
    paths = write_grid(grid, tmp_path / "out")
    data = json.loads(paths[2].read_text(encoding="utf-8"))
    assert len(data["accuracy_f1"]) == 3 and all(len(row) == 3 for row in data["accuracy_f1"])
    assert data["accuracy_f1"][0][0] == pytest.approx(0.888889, abs=1e-5)
    assert data["strategy"] is None and data["escalate"] is False
    assert data["accuracy_f1_sd"][0][0] == 0.0
    plots = write_grid_plots(grid, tmp_path / "plots")
    assert all(p.stat().st_size > 0 for p in plots)


def test_the_cost_cap_stops_paid_reads(case_dir: Path) -> None:
    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    grid = run_grid(
        load_cases([case_dir], RULES), transport, CONFIG, RULES, max_cost_usd=0.0, live=True
    )
    assert transport.requests == []
    assert all(c.failed == 1 for c in grid.cells)


def test_eval_grid_cli_without_recordings_says_how_to_record(tmp_path: Path) -> None:
    case = write_test_case(tmp_path / "tc", good_reading())
    result = CliRunner().invoke(
        app,
        [
            "eval-grid",
            "--case",
            str(case),
            "--fixtures",
            str(tmp_path / "rec"),
            "--env-file",
            str(tmp_path / "none.env"),
        ],
    )
    assert result.exit_code == 1
    assert "### Accuracy" in result.output
    assert "wbcal eval-grid --record" in result.output


def test_eval_grid_cli_rejects_an_unknown_effort(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["eval-grid", "--effort", "turbo"])
    assert result.exit_code == 2


# ---------------------------------------------------------------- the checked-in test case


def test_test_case_1_loads_with_its_holiday_labels_skipped() -> None:
    root = REPO_ROOT / "test_cases"
    cases = load_cases([root], RULES)
    case = next(c for c in cases if c.name == "test_case_1")
    assert case.kind == "real" and case.image.is_file()
    titles = [e.title for e in case.events]
    assert len(titles) == 29  # 32 labelled, minus 3 printed holiday labels (R8)
    assert "Veteran's Day" not in titles and "Christmas Day" not in titles
    by_title = {e.title: e for e in case.events}
    assert by_title["Josh Wedding"].last_date.isoformat() == "2026-11-15"
    assert by_title["In San Diego"].last_date.isoformat() == "2026-12-27"
    assert str(by_title["Indy Vet"].start_time) == "13:30:00"
    assert min(case.dates).isoformat() == "2026-11-01"
    assert max(case.dates).isoformat() == "2027-01-09"


@pytest.mark.parametrize(
    ("read", "truth"),
    [
        ("Thanksgiving", "Thanks Giving"),
        ("Rehearsal", "Rehersal"),
        ("Bedroom slat panels", "Bedroom Slat Pannels"),
        ("Bren's Party", "Bren Party"),
        ("BOTANICAL GARDEN LIGHTS", "Botanical garden lights"),
        ("Natasha Family Christmas", "Natasha Family? Christmas"),
    ],
)
def test_close_enough_titles_count_as_correct(read: str, truth: str) -> None:
    from wbcal.evals.metrics import MATCH_THRESHOLD

    assert title_similarity(read, truth) >= MATCH_THRESHOLD


def test_net_score_counts_every_miss_and_extra_against_n() -> None:
    from wbcal.evals.metrics import Totals

    t = Totals(tp=75, fp=6, fn=12)
    assert t.net_score == pytest.approx((75 - 6 - 12) / 87)
    assert Totals(tp=1, fp=5, fn=1).net_score < 0


def test_the_grid_reports_the_net_score_with_its_spread(case_dir: Path, tmp_path: Path) -> None:
    def flaky(request: ClaudeRequest) -> object:
        reading = good_reading()
        if request.sample == 1:
            reading = _without_last(reading)
        return fake_message(reading, model=request.model, **TOKENS)

    grid = run_grid(
        load_cases([case_dir], RULES),
        ScriptedTransport(flaky),  # type: ignore[arg-type]
        CONFIG,
        RULES,
        models=[HAIKU],
        efforts=["low"],
        repeat=2,
    )
    cell = grid.cells[0]
    assert cell.read_net_scores == [1.0, pytest.approx(0.6)]  # (4 - 0 - 1) / 5
    assert cell.totals.net_score == pytest.approx(0.8)  # (9 - 0 - 1) / 10
    assert "### Net score" in render_grid(grid)
    assert "0.800 ± 0.283 (9 - 0 - 1)" in render_grid(grid)
    data = json.loads(write_grid(grid, tmp_path / "o")[2].read_text(encoding="utf-8"))
    assert data["net_score"] == [[0.8]]
    assert len(write_grid_plots(grid, tmp_path / "p")) == 3


def test_every_read_is_kept_raw_with_its_reasoning(case_dir: Path, tmp_path: Path) -> None:
    from wbcal.contract import WhiteboardReading
    from wbcal.extract.fakes import fake_message as fm

    def thoughtful(request: ClaudeRequest) -> object:
        message = fm(good_reading(), model=request.model, **TOKENS)
        if request.thinking_display == "summarized":
            from anthropic.types import ThinkingBlock

            message.content.insert(
                0, ThinkingBlock(type="thinking", thinking="Grid is Sunday-first.", signature="s")
            )
        return message

    transport = ScriptedTransport(thoughtful)  # type: ignore[arg-type]
    grid = run_grid(
        load_cases([case_dir], RULES),
        transport,
        CONFIG,
        RULES,
        models=[HAIKU],
        efforts=["low", "high"],
        repeat=2,
        thinking_display="summarized",
    )
    assert all(r.thinking_display == "summarized" for r in transport.requests)
    assert all(r.params()["thinking"]["display"] == "summarized" for r in transport.requests)
    paths = write_grid(grid, tmp_path / "out")
    reads = [json.loads(line) for line in paths[3].read_text(encoding="utf-8").splitlines()]
    assert len(reads) == 4
    first = reads[0]
    assert (first["model"], first["effort"], first["sample"]) == (HAIKU, "low", 0)
    assert (first["correct"], first["extra"], first["missed"]) == (5, 0, 0)
    assert first["net_score"] == 1.0 and len(first["events"]) == 5
    call = first["calls"][0]
    assert call["thinking"] == "Grid is Sunday-first."
    assert call["request"]["thinking_display"] == "summarized"
    assert call["response"]["content"][0]["type"] == "thinking"
    # The kept reading parses back into the contract, so measures can be recomputed.
    WhiteboardReading.model_validate(first["reading"])


def test_thinking_display_changes_the_key_only_when_summarized() -> None:
    from dataclasses import replace

    from tests.extract_helpers import TODAY, tiny_image
    from wbcal.extract.request import ClaudeRequest as Req

    base = Req(model=HAIKU, effort="low", image=tiny_image(), today=TODAY, timezone="UTC")
    assert "thinking" not in base.params()
    assert replace(base, thinking_display="omitted").key == base.key
    assert replace(base, thinking_display="summarized").key != base.key
