"""Video material for the escalation strategies: region traces, overlays and cost charts."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from tests.extract_helpers import CONFIG, RULES, TODAY, good_reading, tiny_image
from tests.unit.test_escalation_strategies import region_answer, responder
from wbcal.budget import TokenUsage
from wbcal.cli import app
from wbcal.config import Settings
from wbcal.evals.charts import (
    CostBar,
    EscalationRow,
    Point,
    cost_parts,
    plot_cost_breakdown,
    plot_escalations,
    plot_frontier,
    trace_cost_bar,
)
from wbcal.extract import ClaudeExtractor, TierMode
from wbcal.extract.fakes import ScriptedTransport
from wbcal.extract.trace import load_trace
from wbcal.vision.overlay import REGION, draw_region_escalation

NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)
runner = CliRunner()


def _trace(tmp_path: Path, mode: TierMode) -> Path:
    transport = ScriptedTransport(responder(region_answer("Dentist", "Camping")))
    ex = ClaudeExtractor(transport, CONFIG, RULES, clock=lambda: NOW, mode=mode, trace_dir=tmp_path)
    ex.extract(tiny_image(), TODAY)
    assert ex.last_trace is not None
    return ex.last_trace


# ------------------------------------------------------------------ traces


def test_region_trace_keeps_the_cells_and_crop(tmp_path: Path) -> None:
    trace = load_trace(_trace(tmp_path, TierMode.TIERED_REGION))
    assert trace.tier == "region"
    assert trace.data["response"]["escalation_strategy"] == "region"
    assert trace.region_cells == [(1, 3), (1, 6)]
    assert trace.image_size == (60, 40)
    box = trace.region_crop_box
    if box is not None:
        x, y, w, h = box
        assert x >= 0 and y >= 0 and x + w <= 60 and y + h <= 40
    assert [c["tier"] for c in trace.calls] == ["fast", "region"]


@pytest.mark.parametrize("mode", [TierMode.TIERED_MODEL, TierMode.TIERED_EFFORT])
def test_other_traces_have_no_region(tmp_path: Path, mode: TierMode) -> None:
    trace = load_trace(_trace(tmp_path, mode))
    assert trace.data["response"]["region"] is None
    assert trace.region_cells == [] and trace.region_crop_box is None


# ------------------------------------------------------------------ overlays


def test_region_overlay_marks_cells_and_shows_the_crop() -> None:
    reading = good_reading()
    photo = np.full((400, 700, 3), 255, dtype=np.uint8)
    photo[100:200, 300:400] = 0
    out = draw_region_escalation(
        photo, reading, [(1, 3)], (150, 50, 100, 50), source_size=(350, 200), photo_size=(700, 400)
    )
    assert out.shape[0] == 400 and out.shape[1] > 700
    assert (photo == 255).sum() == photo.size - 100 * 100 * 3  # input untouched
    magenta = np.all(out == REGION, axis=2)
    assert magenta[:, :700].any() and magenta[:, 700:].any()
    # The crop box was scaled 2x: the black square of the photo is in the panel.
    assert (out[:, 700:] == 0).all(axis=2).any()


def test_region_overlay_without_a_crop_says_why() -> None:
    photo = np.full((300, 500, 3), 255, dtype=np.uint8)
    out = draw_region_escalation(
        photo, good_reading(), [(1, 1)], None, source_size=(500, 300), photo_size=(500, 300)
    )
    assert out.shape[1] > 500
    assert np.all(out[:, 500:] == REGION, axis=2).any()


def _overlay(tmp_path: Path, trace: Path, *extra: str) -> object:
    photo = tmp_path / "board.jpg"
    photo.write_bytes(tiny_image().data)
    env = tmp_path / ".env"
    env.write_text("WBCAL_TIMEZONE=UTC\n")
    out = tmp_path / "region.png"
    args = ["overlay", str(photo), str(trace), "--out", str(out), "--env-file", str(env)]
    return runner.invoke(app, [*args, *extra])


def test_overlay_cli_draws_a_region_escalation(tmp_path: Path) -> None:
    result = _overlay(tmp_path, _trace(tmp_path / "t", TierMode.TIERED_REGION), "--region")
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert (tmp_path / "region.png").is_file()


def test_overlay_cli_refuses_region_for_other_traces(tmp_path: Path) -> None:
    result = _overlay(tmp_path, _trace(tmp_path / "t", TierMode.TIERED_EFFORT), "--region")
    assert result.exit_code == 1  # type: ignore[attr-defined]
    assert "not from a region escalation" in result.output  # type: ignore[attr-defined]


def test_overlay_cli_refuses_region_for_a_plain_reading(tmp_path: Path) -> None:
    path = tmp_path / "reading.json"
    path.write_text(good_reading().model_dump_json())
    result = _overlay(tmp_path, path, "--region")
    assert result.exit_code == 1  # type: ignore[attr-defined]
    assert "needs a reading trace" in result.output  # type: ignore[attr-defined]


# ------------------------------------------------------------------ cost charts


def test_cost_parts_add_up_to_the_call_cost() -> None:
    usage = TokenUsage(input_tokens=900, output_tokens=3000, cache_read_tokens=6500)
    parts = cost_parts(usage, "claude-haiku-5-5")
    assert set(parts) == {"cache read", "cache write", "input", "output"}
    assert parts["output"] == pytest.approx(3000 * 0.5 / 1e6)
    assert parts["output"] / sum(parts.values()) > 0.8


def test_trace_cost_bar_matches_the_trace(tmp_path: Path) -> None:
    trace = load_trace(_trace(tmp_path, TierMode.TIERED_MODEL))
    bar = trace_cost_bar("model", trace.calls)
    assert bar.total == pytest.approx(sum(c["cost_usd"] for c in trace.calls), rel=1e-3)


def test_plot_cost_cli_charts_each_trace(tmp_path: Path) -> None:
    traces = [
        _trace(tmp_path / m.value, m) for m in (TierMode.TIERED_MODEL, TierMode.TIERED_REGION)
    ]
    out = tmp_path / "cost.png"
    result = runner.invoke(app, ["plot-cost", *map(str, traces), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "2 reading(s)" in result.output
    assert out.read_bytes()[:4] == b"\x89PNG"


def test_plot_cost_cli_rejects_a_plain_reading(tmp_path: Path) -> None:
    path = tmp_path / "reading.json"
    path.write_text(json.dumps(good_reading().model_dump(mode="json")))
    result = runner.invoke(app, ["plot-cost", str(path), "--out", str(tmp_path / "x.png")])
    assert result.exit_code == 1


def test_charts_draw_with_and_without_data() -> None:
    points = [
        Point("fast only", 0.0024, 0.966, (150, 150, 150)),
        Point("strong only", 0.0872, 0.972, (70, 70, 70)),
        Point("effort escalation", 0.0026, 0.969, (30, 140, 240)),
    ]
    for image in (
        plot_frontier(points),
        plot_frontier([]),
        plot_escalations([EscalationRow("effort", (1, 0, -1), 0.0025, (30, 140, 240))]),
        plot_escalations([]),
        plot_cost_breakdown([CostBar("model", {"input": 0.001, "output": 0.05})]),
        plot_cost_breakdown([]),
    ):
        assert image.ndim == 3 and image.shape[2] == 3
        assert (image != 255).any()


def test_frontier_labels_stay_inside_the_chart() -> None:
    """A point at the right edge gets its label on the left instead of being cut off."""
    points = [Point("strong only", 0.0999, 0.97, (0, 0, 0)), Point("x", 0.001, 0.96, (0, 0, 0))]
    image = plot_frontier(points, size=(1600, 900))
    assert (image[:810, -45:] == 255).all()  # right of the plot area, above the axis labels


# ------------------------------------------------------------------ extract --escalate-above


def test_extract_escalate_above_overrides_the_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wbcal.cli as cli
    import wbcal.extract.transport as transport_module

    transport = ScriptedTransport(responder())
    monkeypatch.setattr(transport_module, "SDKTransport", lambda _client: transport)
    monkeypatch.setattr(cli, "_client", lambda _env: (Settings(_env_file=None), None))  # type: ignore[call-arg]
    monkeypatch.chdir(tmp_path)
    photo = tmp_path / "board.jpg"
    photo.write_bytes(tiny_image().data)
    args = ["extract", str(photo), "--mode", "tiered-effort", "--today", TODAY.isoformat()]
    # mostly_uncertain tags 40%: escalates at the default 20%, not above 50%.
    result = runner.invoke(app, [*args, "--escalate-above", "0.5", "--no-filters"])
    assert result.exit_code == 0, result.output
    assert len(transport.requests) == 1
    result = runner.invoke(app, [*args, "--escalate-above", "0", "--no-filters"])
    assert result.exit_code == 0, result.output
    assert [r.effort for r in transport.requests[1:]] == ["medium", "high"]
    assert runner.invoke(app, [*args, "--escalate-above", "1.5"]).exit_code == 2


def test_extract_as_read_does_not_crop_an_already_cropped_image_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cv2

    import wbcal.cli as cli
    import wbcal.extract.transport as transport_module

    transport = ScriptedTransport(responder(fast=good_reading()))
    monkeypatch.setattr(transport_module, "SDKTransport", lambda _client: transport)
    # Corners that keep the top half: right for a camera frame, wrong for an image already cut.
    settings = Settings(_env_file=None, board_corners="0,0,1,0,1,0.5,0,0.5")  # type: ignore[call-arg]
    monkeypatch.setattr(cli, "_client", lambda _env: (settings, None))
    monkeypatch.chdir(tmp_path)
    photo = tmp_path / "sent_to_claude.jpg"
    rng = np.random.default_rng(1)
    cv2.imwrite(str(photo), rng.integers(0, 255, size=(400, 300, 3), dtype=np.uint8))
    args = ["extract", str(photo), "--mode", "fast", "--today", TODAY.isoformat()]
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, [*args, "--as-read"]).exit_code == 0
    cropped, as_read = (r.image for r in transport.requests)
    assert cropped.height < 300
    assert (as_read.width, as_read.height) == (300, 400)
