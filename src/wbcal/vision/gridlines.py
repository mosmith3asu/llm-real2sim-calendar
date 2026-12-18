"""Find a drawn calendar grid's ruled lines in a board photo, for ``wbcal overlay``.

The contract places dates and events by cell (row, column), not by pixel, so drawing a reading
on the photo needs to know where the cells are. Most boards have a title band, a weekday header
or a margin, so an even grid over the whole photo drifts off the real lines. This finds them:

1. Dark ink is thresholded against the local background (lighting varies across a board).
2. Long horizontal and vertical runs are kept with a morphological open, which drops
   handwriting, and each row and column of pixels is scored by how much of it is ruled line.
3. Peaks of that profile are candidate lines. The reading says how many rows and columns there
   are, so of all evenly spaced sets of ``rows + 1`` (``columns + 1``) positions the one that
   lands on the most candidates wins; each position then snaps to its candidate, so rows of
   slightly different heights still line up.

It is used only for drawing; nothing that reaches the calendar depends on it. When too few
lines are found it returns ``None`` and the caller falls back to an even grid.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import numpy.typing as npt

from wbcal.vision.frames import ImageArray

MIN_COVERAGE = 0.35
"""Share of the image's width (height) a horizontal (vertical) ruled line must cover."""
MIN_MATCHED = 0.7
"""Share of the expected lines that must land on a found line for the grid to count."""
SNAP_TOLERANCE = 0.18
"""How far, as a share of the cell size, an expected line may be from the line it snaps to."""


@dataclass(frozen=True)
class GridLines:
    """The x of each column boundary and the y of each row boundary, left/top to right/bottom."""

    xs: tuple[int, ...]
    ys: tuple[int, ...]

    @property
    def columns(self) -> int:
        return len(self.xs) - 1

    @property
    def rows(self) -> int:
        return len(self.ys) - 1

    @property
    def box(self) -> tuple[int, int, int, int]:
        """``x, y, w, h`` around the whole grid (the ``--grid`` value that matches it)."""
        return self.xs[0], self.ys[0], self.xs[-1] - self.xs[0], self.ys[-1] - self.ys[0]

    def cell(self, row: int, column: int) -> tuple[int, int, int, int]:
        """``x0, y0, x1, y1`` of a 1-based cell."""
        return self.xs[column - 1], self.ys[row - 1], self.xs[column], self.ys[row]

    @classmethod
    def even(cls, x: int, y: int, w: int, h: int, rows: int, columns: int) -> GridLines:
        """Equal cells over the box ``x, y, w, h``."""
        xs = tuple(round(x + c * w / columns) for c in range(columns + 1))
        ys = tuple(round(y + r * h / rows) for r in range(rows + 1))
        return cls(xs, ys)


def _ink(image: ImageArray) -> npt.NDArray[np.uint8]:
    """255 where the pixel is darker than its surroundings (ink), 0 elsewhere."""
    gray = image if image.ndim == 2 else np.min(image, axis=2)
    gray = np.ascontiguousarray(gray, dtype=np.uint8)
    block = max(15, (min(gray.shape) // 30) | 1)
    return np.asarray(
        cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, 15
        ),
        dtype=np.uint8,
    )


def _profile(ink: npt.NDArray[np.uint8], horizontal: bool, cells: int) -> npt.NDArray[np.float64]:
    """Share of each pixel row (``horizontal``) or column covered by long straight runs."""
    h, w = ink.shape
    span = w if horizontal else h
    # Half a cell, but short enough that a hand-drawn, slightly wavy line survives the open.
    length = max(9, min(span // (cells * 2), span // 10))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1) if horizontal else (1, length))
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel)
    # Ruled lines are a few pixels thick and, after a hand-picked warp, often a little tilted:
    # widen them so one line's pixels land in the same few profile bins.
    spread = max(3, (h if horizontal else w) // 160) | 1
    lines = cv2.dilate(lines, np.ones((spread, 1) if horizontal else (1, spread), np.uint8))
    axis = 1 if horizontal else 0
    return np.asarray(np.count_nonzero(lines, axis=axis) / span, dtype=np.float64)


def _peaks(profile: npt.NDArray[np.float64], min_gap: int) -> list[int]:
    """Centres of the runs of strong coverage, merging runs closer than ``min_gap``.

    Strong means at least :data:`MIN_COVERAGE`, or half the best line's coverage when sticky
    notes and writing over the lines keep even the best one short of it.
    """
    if profile.size == 0:
        return []
    threshold = min(MIN_COVERAGE, max(MIN_COVERAGE / 2, float(profile.max()) / 2))
    above = np.flatnonzero(profile >= threshold)
    if above.size == 0:
        return []
    peaks: list[int] = []
    start = prev = int(above[0])
    for pos in (int(p) for p in above[1:]):
        if pos - prev > min_gap:
            peaks.append((start + prev) // 2)
            start = pos
        prev = pos
    peaks.append((start + prev) // 2)
    # A run touching the image edge is the warp's border or the board's frame, not a ruled
    # line; a real grid edge there is still reached by extrapolation and snapping in ``_fit``.
    edge = max(2, profile.size // 200)
    return [p for p in peaks if edge <= p < profile.size - edge]


def _window(profile: npt.NDArray[np.float64], at: float, tolerance: float) -> tuple[int, float]:
    """The strongest profile bin within ``tolerance`` of ``at``, and its coverage."""
    lo = max(0, int(at - tolerance))
    hi = min(len(profile), int(at + tolerance) + 1)
    if lo >= hi:
        return round(at), 0.0
    best = lo + int(np.argmax(profile[lo:hi]))
    return best, float(profile[best])


def _fit(
    profile: npt.NDArray[np.float64], candidates: list[int], count: int
) -> tuple[int, ...] | None:
    """``count + 1`` positions: the evenly spaced set hitting most candidates, then snapped.

    Every pair of candidates ``k`` lines apart proposes a pitch and an offset, so the outer
    lines may be missing (a border at the photo edge, a cropped row) and are extrapolated.
    Ties go to the set whose hits land most exactly and that has more ruled-line coverage at
    its positions, so a faint board edge beats empty wall or a label strip.
    """
    size = len(profile)
    if count < 1 or len(candidates) < 2:
        return None
    best: tuple[float, float] | None = None  # (first, pitch)
    best_key: tuple[int, float] | None = None
    for i, a in enumerate(candidates):
        for b in candidates[i + 1 :]:
            for k in range(1, count + 1):
                pitch = (b - a) / k
                if pitch < size / (count * 3) or pitch * count > size * 1.05:
                    continue
                tolerance = pitch * SNAP_TOLERANCE
                for j in range(count - k + 1):
                    first = a - j * pitch
                    if first < -tolerance or first + count * pitch > size + tolerance:
                        continue
                    spots = [first + n * pitch for n in range(count + 1)]
                    errors = [min(abs(c - e) for c in candidates) for e in spots]
                    hits = sum(1 for e in errors if e <= tolerance)
                    # How exactly the hits land, plus how much ruled line sits at every spot.
                    closeness = sum(max(0.0, 1 - e / tolerance) for e in errors)
                    evidence = sum(_window(profile, e, tolerance)[1] for e in spots)
                    key = (hits, closeness + evidence)
                    if best_key is None or key > best_key:
                        best_key, best = key, (first, pitch)
    if best is None or best_key is None or best_key[0] < MIN_MATCHED * (count + 1):
        return None
    first, pitch = best
    tolerance = pitch * SNAP_TOLERANCE
    positions: list[int] = []
    for n in range(count + 1):
        expected = first + n * pitch
        nearest = min(candidates, key=lambda c: abs(c - expected))
        if abs(nearest - expected) <= tolerance:
            snapped = nearest
        else:
            at, coverage = _window(profile, expected, tolerance)
            snapped = at if coverage >= MIN_COVERAGE / 3 else round(expected)
        positions.append(min(size - 1, max(0, snapped)))
    return tuple(positions)


def find_grid_lines(image: ImageArray, rows: int, columns: int) -> GridLines | None:
    """The ruled grid of ``rows`` x ``columns`` cells in ``image``, or ``None`` if not found."""
    if rows < 1 or columns < 1:
        return None
    h, w = image.shape[:2]
    ink = _ink(image)
    rows_profile = _profile(ink, True, columns)
    columns_profile = _profile(ink, False, rows)
    ys = _fit(rows_profile, _peaks(rows_profile, max(3, h // 200)), rows)
    xs = _fit(columns_profile, _peaks(columns_profile, max(3, w // 200)), columns)
    if xs is None or ys is None:
        return None
    return GridLines(xs, ys)
