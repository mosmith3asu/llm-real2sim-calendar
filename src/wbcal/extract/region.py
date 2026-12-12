"""Region escalation: re-read only the cells that hold tagged items (docs/escalation.md).

The fast reading's grid passed the date check, so only some of its items are in doubt. Instead
of a whole-board re-read, the strong model gets the photo, the checked grid, the list of cells
holding ``[?]``/``[!]`` items and an enlarged crop around them, and reports the items in those
cells (a :class:`~wbcal.contract.RegionReading`). Code then swaps the fast reading's items in
those cells for the strong model's. Everything here is deterministic: the model only reads.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import math

from PIL import Image

from wbcal.contract import BoardEvent, GridLayout, RegionReading, WhiteboardReading
from wbcal.extract.image import JPEG_QUALITY, MAX_LONG_EDGE, BoardImage
from wbcal.extract.request import RegionCell, RegionSpec
from wbcal.rules import RenderedReading, Tag

REGION_PROMPT = "region_v1"
"""The versioned system prompt for region re-reads (``src/wbcal/prompts/region_v1.md``)."""

CROP_MAX_SHARE = 0.5
"""No crop when the padded cells cover more than this share of the board: it would add little."""

CROP_MAX_SCALE = 3.0
"""Enlarge a crop at most this much (and never past the API's working size)."""

_MAX_SPAN_DAYS = 62

Cell = tuple[int, int]


def cells_of(event: BoardEvent, reading: WhiteboardReading) -> set[Cell]:
    """The grid cells an item occupies: its own anchors, or the cells of its dates."""
    if event.anchors:
        return {(c.row, c.column) for c in event.anchors}
    by_date = {a.date: (a.row, a.column) for a in reading.anchors}
    cells: set[Cell] = set()
    day = event.start_date
    end = min(max(event.end_date, day), day + dt.timedelta(days=_MAX_SPAN_DAYS))
    while day <= end:
        if day in by_date:
            cells.add(by_date[day])
        day += dt.timedelta(days=1)
    return cells


def disputed_cells(reading: WhiteboardReading, rendered: RenderedReading) -> tuple[RegionCell, ...]:
    """Every cell holding an item that was tagged ``[?]`` or ``[!]``, sorted, with its date."""
    cells: set[Cell] = set()
    for event in rendered.events:
        if event.tag is not Tag.CLEAR:
            cells |= cells_of(reading.events[event.source_index], reading)
    dates = {(a.row, a.column): a.date for a in reading.anchors}
    return tuple(RegionCell(row, col, dates.get((row, col))) for row, col in sorted(cells))


def grid_json(reading: WhiteboardReading) -> str:
    """The checked layout and the date of every anchored cell, as compact JSON."""
    grid = {
        "layout": reading.layout.model_dump(mode="json"),
        "cell_dates": {f"{a.row},{a.column}": a.date.isoformat() for a in reading.anchors},
    }
    return json.dumps(grid, separators=(",", ":"))


def crop_box(
    width: int, height: int, layout: GridLayout, cells: tuple[RegionCell, ...]
) -> tuple[int, int, int, int] | None:
    """``(x, y, w, h)`` around ``cells`` plus one cell of margin, from an even grid estimate.

    The grid is assumed to fill the image evenly; real boards have labels and margins, which is
    what the one-cell margin is for. ``None`` when the box covers most of the board.
    """
    if not cells:
        return None
    rows, cols = max(layout.rows, 1), max(layout.columns, 1)
    r0 = max(1, min(c.row for c in cells) - 1)
    r1 = min(rows, max(c.row for c in cells) + 1)
    c0 = max(1, min(c.column for c in cells) - 1)
    c1 = min(cols, max(c.column for c in cells) + 1)
    if r0 > r1 or c0 > c1:  # cells outside the stated grid: no sensible crop
        return None
    cell_w, cell_h = width / cols, height / rows
    x0, y0 = math.floor((c0 - 1) * cell_w), math.floor((r0 - 1) * cell_h)
    x1, y1 = min(width, math.ceil(c1 * cell_w)), min(height, math.ceil(r1 * cell_h))
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0 or w * h > CROP_MAX_SHARE * width * height:
        return None
    return x0, y0, w, h


def enlarged_crop(image: BoardImage, box: tuple[int, int, int, int]) -> bytes:
    """The ``box`` of ``image``, enlarged up to :data:`CROP_MAX_SCALE`, as JPEG bytes."""
    x, y, w, h = box
    with Image.open(io.BytesIO(image.data)) as img:
        crop = img.convert("RGB").crop((x, y, x + w, y + h))
    scale = min(CROP_MAX_SCALE, MAX_LONG_EDGE / max(w, h))
    if scale > 1.0:
        crop = crop.resize(
            (max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS
        )
    buffer = io.BytesIO()
    crop.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


def region_spec(
    image: BoardImage, reading: WhiteboardReading, cells: tuple[RegionCell, ...]
) -> RegionSpec:
    """Everything the region re-read sends besides the photo itself."""
    box = crop_box(image.width, image.height, reading.layout, cells)
    crop = enlarged_crop(image, box) if box is not None else None
    return RegionSpec(grid_json=grid_json(reading), cells=cells, crop=crop, crop_box=box)


def merge_region(
    reading: WhiteboardReading, cells: tuple[RegionCell, ...], region: RegionReading
) -> tuple[WhiteboardReading, int]:
    """The fast reading with its items in ``cells`` replaced by the region re-read's.

    Items that touch any of ``cells`` are replaced, clear ones included, because the strong
    model reports every item in those cells. Re-read items that touch none of ``cells`` are
    dropped (the model was told to leave them out). Returns the merged reading and how many
    re-read items were dropped. Layout and anchors are the fast reading's, so the date check
    result does not change.
    """
    target = {(c.row, c.column) for c in cells}
    kept = [e for e in reading.events if not cells_of(e, reading) & target]
    added = [e for e in region.events if cells_of(e, reading) & target]
    marks = list(reading.non_event_marks)
    marks += [m for m in region.non_event_marks if m not in marks]
    merged = reading.model_copy(update={"events": kept + added, "non_event_marks": marks})
    return merged, len(region.events) - len(added)
