"""Draw a reading on top of the board photo it came from (``wbcal overlay``).

The contract places dates and events by grid cell (row, column), not by pixel. ``wbcal overlay``
finds the board's ruled lines (:mod:`wbcal.vision.gridlines`) and draws each cell on them; when
none are found, or ``--grid`` is given, the cells are equal over ``grid_box`` (default: the whole
photo). It is an illustration of what Claude read, not a measurement.

Colours follow the tags the rules give each item: green for clear, amber for ``[?]``, red for
``[!]`` and grey for items that are not synced (holiday labels, crossed out, outside the window).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from wbcal.contract import CellRef, WhiteboardReading
from wbcal.rules import RenderedReading, Tag
from wbcal.vision.frames import ImageArray
from wbcal.vision.gridlines import GridLines

# BGR
Colour = tuple[int, int, int]
CLEAR = (60, 170, 60)
UNCERTAIN = (0, 165, 245)
UNREADABLE = (40, 40, 220)
SKIPPED = (150, 150, 150)
GRID = (200, 120, 40)
_TAG_COLOURS: dict[Tag, Colour] = {
    Tag.CLEAR: CLEAR,
    Tag.UNCERTAIN: UNCERTAIN,
    Tag.UNREADABLE: UNREADABLE,
}
_FONT = cv2.FONT_HERSHEY_SIMPLEX


@dataclass(frozen=True)
class GridBox:
    """Where the grid sits in the photo, in pixels."""

    x: int
    y: int
    w: int
    h: int


def _grid(
    lines: GridLines | None, box: GridBox | None, size: tuple[int, int], rows: int, cols: int
) -> GridLines:
    """The found ``lines`` if they match the reading's grid, else equal cells over ``box``."""
    if lines is not None and (lines.rows, lines.columns) == (rows, cols):
        return lines
    w, h = size
    b = box or GridBox(0, 0, w, h)
    return GridLines.even(b.x, b.y, b.w, b.h, rows, cols)


def _cell_rect(grid: GridLines, cell: CellRef) -> tuple[int, int, int, int]:
    return grid.cell(cell.row, cell.column)


def _put(img: ImageArray, text: str, org: tuple[int, int], scale: float, colour: Colour) -> None:
    thickness = max(1, round(scale * 2))
    cv2.putText(img, text, org, _FONT, scale, (255, 255, 255), thickness + 2, cv2.LINE_AA)
    cv2.putText(img, text, org, _FONT, scale, colour, thickness, cv2.LINE_AA)


def _fit_text(text: str, width: int, scale: float) -> str:
    while text and cv2.getTextSize(text, _FONT, scale, 1)[0][0] > width:
        text = text[:-2] + "~" if len(text) > 2 else ""
    return text


def draw_reading(
    image: ImageArray,
    reading: WhiteboardReading,
    rendered: RenderedReading,
    *,
    grid_box: GridBox | None = None,
    lines: GridLines | None = None,
    caption: str = "",
) -> ImageArray:
    """``image`` with the grid, the resolved dates and each event drawn on it, plus a legend.

    ``lines`` (found ruled lines) win over ``grid_box`` when they have the reading's rows and
    columns.
    """
    h, w = image.shape[:2]
    rows, cols = reading.layout.rows, reading.layout.columns
    grid = _grid(lines, grid_box, (w, h), rows, cols)
    canvas = image.copy()
    fill = image.copy()
    cell_h = grid.box[3] / rows
    scale = max(0.35, min(1.2, cell_h / 120))
    line = int(28 * scale) + 4

    tags: dict[int, Colour] = {e.source_index: _TAG_COLOURS[e.tag] for e in rendered.events}
    titles: dict[int, str] = {e.source_index: e.fields.title for e in rendered.events}
    for s in rendered.skipped:
        tags.setdefault(s.source_index, SKIPPED)
        titles.setdefault(s.source_index, f"{s.title} ({s.reason.value})")
    anchor_cells = {a.date: CellRef(row=a.row, column=a.column) for a in reading.anchors}

    def cells_of(index: int) -> list[CellRef]:
        event = reading.events[index]
        if event.anchors:
            return [c for c in event.anchors if c.row <= rows and c.column <= cols]
        cell = anchor_cells.get(event.start_date)
        return [cell] if cell is not None else []

    for index in range(len(reading.events)):
        for cell in cells_of(index):
            x0, y0, x1, y1 = _cell_rect(grid, cell)
            cv2.rectangle(fill, (x0, y0), (x1, y1), tags.get(index, SKIPPED), -1)
    canvas = np.asarray(cv2.addWeighted(fill, 0.25, canvas, 0.75, 0), dtype=np.uint8)
    # Labels go on top of the tint so they stay sharp; several items in a cell stack down.
    stacked: dict[tuple[int, int], int] = {}
    for index, event in enumerate(reading.events):
        cells = cells_of(index)
        if not cells:
            continue
        x0, y0, x1, _ = _cell_rect(grid, cells[0])
        slot = stacked.get((cells[0].row, cells[0].column), 0)
        stacked[(cells[0].row, cells[0].column)] = slot + 1
        label = _fit_text(titles.get(index, event.title), x1 - x0 - 8, scale)
        _put(canvas, label, (x0 + 4, y0 + line * (slot + 2)), scale, tags.get(index, SKIPPED))

    for y in grid.ys:
        cv2.line(canvas, (grid.xs[0], y), (grid.xs[-1], y), GRID, 1, cv2.LINE_AA)
    for x in grid.xs:
        cv2.line(canvas, (x, grid.ys[0]), (x, grid.ys[-1]), GRID, 1, cv2.LINE_AA)
    for anchor in reading.anchors:
        if anchor.row > rows or anchor.column > cols:
            continue
        x0, y0, _, _ = _cell_rect(grid, CellRef(row=anchor.row, column=anchor.column))
        _put(canvas, anchor.date.strftime("%m-%d"), (x0 + 4, y0 + line), scale, GRID)

    return _with_legend(canvas, reading, rendered, caption)


def _with_legend(
    canvas: ImageArray, reading: WhiteboardReading, rendered: RenderedReading, caption: str
) -> ImageArray:
    w = canvas.shape[1]
    bar = np.full((70, w, 3), 255, dtype=np.uint8)
    x = 10
    for name, colour in (
        ("clear", CLEAR),
        ("[?] uncertain", UNCERTAIN),
        ("[!] unreadable", UNREADABLE),
        ("not synced", SKIPPED),
        ("grid + resolved date", GRID),
    ):
        cv2.rectangle(bar, (x, 10), (x + 18, 28), colour, -1)
        cv2.putText(bar, name, (x + 24, 25), _FONT, 0.5, (30, 30, 30), 1, cv2.LINE_AA)
        x += 34 + cv2.getTextSize(name, _FONT, 0.5, 1)[0][0]
    info = (
        f"{reading.layout.description} | {len(reading.anchors)} dates, "
        f"{len(rendered.events)} events, {rendered.tagged_ratio:.0%} tagged, "
        f"alignment {'ok' if rendered.alignment.ok else 'FAILED'}"
    )
    if caption:
        info = f"{caption} | {info}"
    cv2.putText(bar, _fit_text(info, w - 20, 0.5), (10, 55), _FONT, 0.5, (30, 30, 30), 1)
    return np.vstack([canvas, bar])


REGION = (180, 60, 200)
"""Magenta: the cells and crop box of a region escalation."""


def draw_region_escalation(
    picture: ImageArray,
    reading: WhiteboardReading,
    cells: list[tuple[int, int]],
    crop_box: tuple[int, int, int, int] | None,
    *,
    source_size: tuple[int, int],
    photo_size: tuple[int, int],
    grid_box: GridBox | None = None,
    lines: GridLines | None = None,
) -> ImageArray:
    """Mark a region escalation on an overlay from :func:`draw_reading`.

    The re-read cells get a thick outline, the crop box (in the coordinates of the image Claude
    read, ``source_size``) a dashed one, and the crop itself is shown enlarged in a panel on the
    right, so the video can show what the strong model was sent. ``photo_size`` is the size of
    the photo the overlay was drawn on; boxes are scaled when the two differ.
    """
    pw, ph = photo_size
    canvas = picture.copy()
    rows, cols = reading.layout.rows, reading.layout.columns
    grid = _grid(lines, grid_box, (pw, ph), rows, cols)
    thickness = max(2, round(ph / 300))
    for row, col in cells:
        if row > rows or col > cols:
            continue
        x0, y0, x1, y1 = _cell_rect(grid, CellRef(row=row, column=col))
        cv2.rectangle(canvas, (x0, y0), (x1, y1), REGION, thickness + 1, cv2.LINE_AA)
    panel_rows = canvas.shape[0]
    if crop_box is None:
        note = np.full((panel_rows, max(240, pw // 4), 3), 255, dtype=np.uint8)
        _put(note, "region re-read:", (12, 40), 0.7, REGION)
        _put(note, f"{len(cells)} cells, no crop", (12, 75), 0.7, REGION)
        _put(note, "(cells cover most", (12, 110), 0.6, REGION)
        _put(note, " of the board)", (12, 140), 0.6, REGION)
        return np.hstack([canvas, note])
    sx, sy = pw / source_size[0], ph / source_size[1]
    x, y, w, h = crop_box
    x0, y0 = round(x * sx), round(y * sy)
    x1, y1 = min(pw, round((x + w) * sx)), min(ph, round((y + h) * sy))
    for start in range(x0, x1, 24):
        end = min(start + 12, x1)
        cv2.line(canvas, (start, y0), (end, y0), REGION, thickness, cv2.LINE_AA)
        cv2.line(canvas, (start, y1), (end, y1), REGION, thickness, cv2.LINE_AA)
    for start in range(y0, y1, 24):
        end = min(start + 12, y1)
        cv2.line(canvas, (x0, start), (x0, end), REGION, thickness, cv2.LINE_AA)
        cv2.line(canvas, (x1, start), (x1, end), REGION, thickness, cv2.LINE_AA)
    crop = picture[y0:y1, x0:x1]
    if crop.size == 0:
        return canvas
    scale = (panel_rows - 60) / crop.shape[0]
    width = max(1, round(crop.shape[1] * scale))
    if width > pw:  # keep the panel no wider than the photo
        scale = pw / crop.shape[1]
        width = pw
    enlarged = cv2.resize(
        crop, (width, max(1, round(crop.shape[0] * scale))), interpolation=cv2.INTER_CUBIC
    )
    panel = np.full((panel_rows, width + 20, 3), 255, dtype=np.uint8)
    panel[50 : 50 + enlarged.shape[0], 10 : 10 + width] = enlarged
    cv2.rectangle(panel, (9, 49), (10 + width, 50 + enlarged.shape[0]), REGION, 2)
    _put(panel, f"sent to the strong model ({len(cells)} cells)", (10, 34), 0.6, REGION)
    return np.hstack([canvas, panel])
