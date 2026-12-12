"""Escalation strategies (docs/escalation.md): model (default), effort and region."""

from __future__ import annotations

import datetime as dt
import io
from collections.abc import Callable
from dataclasses import replace

import numpy as np
import pytest
from anthropic.types import Message
from PIL import Image

from tests.extract_helpers import (
    CONFIG,
    FAST,
    RULES,
    STRONG,
    TODAY,
    good_reading,
    misaligned,
    mostly_uncertain,
    tiny_image,
)
from tests.factories import board_event
from wbcal.config import EscalationStrategy, Settings
from wbcal.contract import Legibility, RegionReading, WhiteboardReading
from wbcal.extract import ClaudeExtractor, Tier, TierMode
from wbcal.extract.claude import ExtractorConfig
from wbcal.extract.compare import format_tiers
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.image import prepare_image
from wbcal.extract.region import (
    CROP_MAX_SCALE,
    REGION_PROMPT,
    cells_of,
    crop_box,
    disputed_cells,
    enlarged_crop,
    merge_region,
)
from wbcal.extract.request import ClaudeRequest, RegionCell, RegionSpec
from wbcal.prompts import system_prompt
from wbcal.rules import ReadContext, Tag, render_reading

NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)
D = dt.date


def extractor(transport: ScriptedTransport, **kw: object) -> ClaudeExtractor:
    return ClaudeExtractor(transport, CONFIG, RULES, clock=lambda: NOW, **kw)  # type: ignore[arg-type]


def region_answer(*titles: str) -> RegionReading:
    """A clear re-read of the two shaky items in ``mostly_uncertain(good_reading())``."""
    clean = good_reading()
    events = [e for e in clean.events if e.title in titles]
    return RegionReading(events=events)


def responder(
    region: RegionReading | None = None, *, fast: WhiteboardReading | None = None
) -> Callable[[ClaudeRequest], Message]:
    fast_reading = fast if fast is not None else mostly_uncertain(good_reading())

    def respond(request: ClaudeRequest) -> Message:
        if request.region is not None:
            assert region is not None
            return fake_message(region.model_dump_json(), model=STRONG, output_tokens=500)
        if request.model == STRONG:
            return fake_message(good_reading(), model=STRONG)
        if request.effort == "high":
            return fake_message(good_reading())
        return fake_message(fast_reading)

    return respond


# ------------------------------------------------------------------ settings and modes


def test_default_strategy_is_the_original_whole_board_strong_read() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.escalation_strategy is EscalationStrategy.MODEL
    assert ExtractorConfig.from_settings(settings).escalation is EscalationStrategy.MODEL
    assert TierMode.TIERED.strategy(EscalationStrategy.EFFORT) is EscalationStrategy.EFFORT
    assert TierMode.TIERED_REGION.strategy(EscalationStrategy.MODEL) is EscalationStrategy.REGION
    assert not TierMode.FAST_ONLY.is_tiered
    assert TierMode.TIERED_EFFORT.is_tiered


def test_settings_read_the_strategy_and_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WBCAL_ESCALATION_STRATEGY", "region")
    monkeypatch.setenv("WBCAL_EFFORT_ESCALATED", "max")
    config = ExtractorConfig.from_settings(Settings(_env_file=None))  # type: ignore[call-arg]
    assert config.escalation is EscalationStrategy.REGION
    assert config.tier(Tier.BOOSTED).model == config.fast.model
    assert config.tier(Tier.BOOSTED).effort == "max"
    assert config.tier(Tier.REGION) == config.strong


# ------------------------------------------------------------------ effort


def test_effort_escalation_rereads_with_the_fast_model_at_higher_effort() -> None:
    transport = ScriptedTransport(responder())
    result = extractor(transport, mode=TierMode.TIERED_EFFORT).extract(tiny_image(), TODAY)
    assert [(r.model, r.effort) for r in transport.requests] == [
        (FAST, "medium"),
        (FAST, "high"),
    ]
    assert result.tier is Tier.BOOSTED
    assert result.model == FAST
    assert result.escalation_strategy is EscalationStrategy.EFFORT
    assert result.rendered.tagged_ratio == 0.0
    assert result.fast_rendered is not None and result.fast_rendered.tagged_ratio == 0.4
    assert [a.tier for a in result.attempts] == [Tier.FAST, Tier.BOOSTED]
    assert "BOOSTED" in format_tiers(result)


def test_tiered_mode_follows_the_configured_strategy() -> None:
    transport = ScriptedTransport(responder())
    config = replace(CONFIG, escalation=EscalationStrategy.EFFORT)
    ex = ClaudeExtractor(transport, config, RULES, clock=lambda: NOW)
    assert ex.extract(tiny_image(), TODAY).tier is Tier.BOOSTED


def test_forced_model_mode_ignores_the_configured_strategy() -> None:
    transport = ScriptedTransport(responder())
    config = replace(CONFIG, escalation=EscalationStrategy.EFFORT)
    ex = ClaudeExtractor(transport, config, RULES, clock=lambda: NOW, mode=TierMode.TIERED_MODEL)
    result = ex.extract(tiny_image(), TODAY)
    assert result.tier is Tier.STRONG
    assert result.escalation_strategy is EscalationStrategy.MODEL


# ------------------------------------------------------------------ region


def test_region_escalation_rereads_only_the_tagged_cells_and_merges() -> None:
    transport = ScriptedTransport(responder(region_answer("Dentist", "Camping")))
    result = extractor(transport, mode=TierMode.TIERED_REGION).extract(tiny_image(), TODAY)
    fast_request, region_request = transport.requests
    assert fast_request.region is None
    assert region_request.region is not None
    assert region_request.model == STRONG
    assert region_request.prompt_version == REGION_PROMPT
    assert [(c.row, c.column) for c in region_request.region.cells] == [(1, 3), (1, 6)]
    assert [c.date for c in region_request.region.cells] == [D(2026, 11, 3), D(2026, 11, 6)]
    assert result.tier is Tier.REGION
    assert result.escalation_strategy is EscalationStrategy.REGION
    assert sorted(e.fields.title for e in result.rendered.events) == [
        "Book club",
        "Camping",
        "Dentist",
        "Mom",
        "Run",
    ]
    assert result.rendered.tagged_ratio == 0.0
    assert result.alignment.ok
    # The layout and anchors are the fast reading's: only events in the cells changed.
    assert result.reading.anchors == good_reading().anchors
    assert all("region re-read" in e.fields.description for e in result.rendered.events)
    assert [a.tier for a in result.attempts] == [Tier.FAST, Tier.REGION]
    assert result.attempts[1].alignment_ok is True


def test_region_request_sends_the_grid_cells_and_region_schema() -> None:
    transport = ScriptedTransport(responder(region_answer("Dentist", "Camping")))
    extractor(transport, mode=TierMode.TIERED_REGION).extract(tiny_image(), TODAY)
    region_request = transport.requests[1]
    params = region_request.params()
    assert params["system"][0]["text"] == system_prompt(REGION_PROMPT)
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    content = params["messages"][0]["content"]
    assert content[0]["type"] == "image"
    text = content[-1]["text"]
    assert "row 1, column 3 (Tue 2026-11-03)" in text
    assert '"cell_dates"' in text
    schema = params["output_config"]["format"]["schema"]
    assert set(schema["properties"]) == {"events", "non_event_marks"}
    assert params["output_config"]["effort"] == "high"
    assert "temperature" not in params


def test_region_rereads_that_stray_outside_the_cells_are_dropped() -> None:
    stray = board_event("Gym", D(2026, 11, 9), first_sunday=D(2026, 11, 1))
    answer = region_answer("Dentist", "Camping")
    answer = answer.model_copy(update={"events": [*answer.events, stray]})
    transport = ScriptedTransport(responder(answer))
    result = extractor(transport, mode=TierMode.TIERED_REGION).extract(tiny_image(), TODAY)
    assert "Gym" not in {e.fields.title for e in result.rendered.events}
    assert len(result.rendered.events) == 5


def test_region_falls_back_to_a_whole_board_read_when_the_grid_is_in_doubt() -> None:
    transport = ScriptedTransport(responder(fast=misaligned(good_reading())))
    result = extractor(transport, mode=TierMode.TIERED_REGION).extract(tiny_image(), TODAY)
    assert [r.model for r in transport.requests] == [FAST, FAST, STRONG]
    assert all(r.region is None for r in transport.requests)
    assert result.tier is Tier.STRONG
    assert result.escalation_strategy is EscalationStrategy.MODEL
    assert result.escalation_reasons[-1] == (
        "region re-read not possible (date check failed): whole board"
    )


def test_region_falls_back_when_a_guard_asked_for_the_escalation() -> None:
    transport = ScriptedTransport(responder(fast=good_reading()))
    ex = extractor(
        transport, mode=TierMode.TIERED_REGION, escalation_check=lambda _: "plan trips the guard"
    )
    result = ex.extract(tiny_image(), TODAY)
    assert result.tier is Tier.STRONG
    assert transport.requests[-1].region is None


def test_failed_region_reread_keeps_the_fast_reading() -> None:
    def respond(request: ClaudeRequest) -> Message:
        if request.region is not None:
            return fake_message("", model=STRONG, stop_reason="refusal")
        return fake_message(mostly_uncertain(good_reading()))

    transport = ScriptedTransport(respond)
    result = extractor(transport, mode=TierMode.TIERED_REGION).extract(tiny_image(), TODAY)
    assert result.tier is Tier.FAST
    assert result.escalated
    assert result.rendered.tagged_ratio == pytest.approx(0.4)


def test_guard_escalation_is_always_a_whole_board_strong_read() -> None:
    transport = ScriptedTransport(responder(fast=good_reading()))
    config = replace(CONFIG, escalation=EscalationStrategy.REGION)
    ex = ClaudeExtractor(transport, config, RULES, clock=lambda: NOW)
    strong = ex.escalate(tiny_image(), TODAY, "plan trips the guard")
    assert strong.tier is Tier.STRONG
    assert strong.escalation_strategy is EscalationStrategy.MODEL
    assert transport.requests[-1].region is None


# ------------------------------------------------------------------ region helpers


def test_disputed_cells_cover_every_cell_of_tagged_items() -> None:
    r = mostly_uncertain(good_reading())
    rendered = render_reading(r, RULES, ReadContext(model=FAST, run_id=""), None)
    cells = disputed_cells(r, rendered)
    assert [(c.row, c.column) for c in cells] == [(1, 3), (1, 6)]
    assert sum(e.tag is not Tag.CLEAR for e in rendered.events) == 2


def test_cells_of_falls_back_to_the_dates_when_an_item_has_no_anchors() -> None:
    r = good_reading()
    bar = board_event("Trip", D(2026, 11, 6), D(2026, 11, 9))  # no anchors
    assert cells_of(bar, r) == {(1, 6), (1, 7), (2, 1), (2, 2)}


def test_merge_replaces_every_item_in_the_cells_and_keeps_the_rest() -> None:
    r = good_reading()
    smudged = board_event(
        "Mo?", D(2026, 11, 12), legibility=Legibility.UNCERTAIN, first_sunday=D(2026, 11, 1)
    )
    r = r.model_copy(update={"events": [*r.events, smudged]})
    cell = (RegionCell(2, 5, D(2026, 11, 12)),)
    reread = RegionReading(
        events=[board_event("Mom", D(2026, 11, 12), color="red", first_sunday=D(2026, 11, 1))],
        non_event_marks=["a heart"],
    )
    merged, dropped = merge_region(r, cell, reread)
    assert dropped == 0
    titles = [e.title for e in merged.events]
    assert titles.count("Mom") == 1 and "Mo?" not in titles
    assert {"Dentist", "Camping", "Book club", "Run"} <= set(titles)
    assert merged.non_event_marks == ["a heart"]
    assert merged.layout == r.layout and merged.anchors == r.anchors


def test_crop_box_is_skipped_when_it_would_cover_most_of_the_board() -> None:
    layout = good_reading().layout  # 7 columns x 2 rows
    assert crop_box(700, 200, layout, (RegionCell(1, 1, None), RegionCell(2, 7, None))) is None
    assert crop_box(700, 200, layout, ()) is None
    assert crop_box(700, 200, layout, (RegionCell(9, 9, None),)) is None


def test_crop_box_pads_one_cell_and_the_crop_is_enlarged() -> None:
    layout = good_reading().layout.model_copy(update={"rows": 6})
    box = crop_box(700, 600, layout, (RegionCell(3, 4, None),))
    assert box == (200, 100, 300, 300)  # columns 3-5, rows 2-4
    frame = np.zeros((600, 700, 3), dtype=np.uint8)
    image = prepare_image(frame, find_board=False)
    with Image.open(io.BytesIO(enlarged_crop(image, box))) as crop:
        assert crop.size == (round(300 * CROP_MAX_SCALE), round(300 * CROP_MAX_SCALE))


def test_region_request_key_covers_cells_and_crop_but_board_keys_do_not_change() -> None:
    base = ClaudeRequest(
        model=STRONG, effort="high", image=tiny_image(), today=TODAY, timezone="UTC"
    )
    spec = RegionSpec(grid_json="{}", cells=(RegionCell(1, 3, None),))
    with_region = replace(base, region=spec)
    other_cells = replace(base, region=replace(spec, cells=(RegionCell(1, 4, None),)))
    with_crop = replace(base, region=replace(spec, crop=b"jpeg", crop_box=(0, 0, 1, 1)))
    keys = {base.key, with_region.key, other_cells.key, with_crop.key}
    assert len(keys) == 4
    assert "region_cells" not in base.describe()
    assert with_crop.describe()["region_crop_box"] == (0, 0, 1, 1)
    assert "jpeg" not in str(with_crop.describe())
