"""Find the whiteboard in a camera frame, with no markers on the board (CLAUDE.md rule 6).

The board is found as the largest bright quadrilateral in the frame. Grid lines and writing
split the white surface into pieces, so the bright mask is closed with a kernel wider than a
marker stroke before contours are traced. When detection fails, the whole frame is used instead.

Two manual overrides skip detection entirely. ``WBCAL_BOARD_CORNERS`` holds four corners the user
clicked with ``wbcal board select`` (stored as fractions of the frame, so they survive a change
of capture size); it wins over ``WBCAL_BOARD_CROP``, an axis-aligned ``x,y,w,h`` rectangle.
Layout and perspective inside the board are Claude's job; this module only crops.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import cv2
import numpy as np
import numpy.typing as npt

from wbcal.vision.frames import ImageArray

Point = tuple[float, float]
Corners = tuple[Point, Point, Point, Point]
"""Four corners: top-left, top-right, bottom-right, bottom-left."""

MIN_BOARD_FRACTION = 0.12
"""A candidate smaller than this share of the frame is not a board."""

MIN_MANUAL_FRACTION = 0.01
"""Hand-picked corners enclosing less than this share of the frame are a mis-click."""


class RegionSource(StrEnum):
    DETECTED = "detected"
    MANUAL = "manual"
    FULL_FRAME = "full_frame"


@dataclass(frozen=True, slots=True)
class BoardRegion:
    """The board's four corners in frame pixels: top-left, top-right, bottom-right, bottom-left."""

    corners: Corners
    source: RegionSource

    @classmethod
    def from_crop(cls, crop: tuple[int, int, int, int]) -> BoardRegion:
        """An axis-aligned region from ``(x, y, w, h)``."""
        x, y, w, h = crop
        return cls(
            corners=((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
            source=RegionSource.MANUAL,
        )

    @classmethod
    def from_fractions(cls, corners: Corners, width: int, height: int) -> BoardRegion:
        """A hand-picked region from corners given as fractions (0-1) of a frame's size."""
        tl, tr, br, bl = ((x * width, y * height) for x, y in corners)
        return cls(corners=(tl, tr, br, bl), source=RegionSource.MANUAL)

    def to_fractions(self, width: int, height: int) -> Corners:
        """The corners as fractions of a ``width x height`` frame (see :meth:`from_fractions`)."""
        tl, tr, br, bl = ((x / width, y / height) for x, y in self.corners)
        return (tl, tr, br, bl)

    @classmethod
    def full_frame(cls, width: int, height: int) -> BoardRegion:
        return cls(
            corners=((0, 0), (width, 0), (width, height), (0, height)),
            source=RegionSource.FULL_FRAME,
        )

    def as_array(self) -> npt.NDArray[np.float32]:
        return np.array(self.corners, dtype=np.float32)

    def bounding_crop(self) -> tuple[int, int, int, int]:
        """The smallest ``(x, y, w, h)`` rectangle that contains the region."""
        xs = [p[0] for p in self.corners]
        ys = [p[1] for p in self.corners]
        x0, y0 = max(0, int(min(xs))), max(0, int(min(ys)))
        return (x0, y0, round(max(xs)) - x0, round(max(ys)) - y0)

    def output_size(self, width: int) -> tuple[int, int]:
        """``(w, h)`` for a rectified crop ``width`` pixels wide that keeps the aspect ratio."""
        tl, tr, br, bl = (np.array(p) for p in self.corners)
        top = float(np.linalg.norm(tr - tl))
        bottom = float(np.linalg.norm(br - bl))
        left = float(np.linalg.norm(bl - tl))
        right = float(np.linalg.norm(br - tr))
        board_w = max(top, bottom, 1.0)
        board_h = max(left, right, 1.0)
        return width, max(1, round(width * board_h / board_w))


def order_corners(points: npt.NDArray[np.floating]) -> Corners:
    """Order four points as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(points, dtype=np.float64).reshape(4, 2)
    sums = pts.sum(axis=1)
    diffs = pts[:, 1] - pts[:, 0]
    tl = pts[int(np.argmin(sums))]
    br = pts[int(np.argmax(sums))]
    tr = pts[int(np.argmin(diffs))]
    bl = pts[int(np.argmax(diffs))]
    return (
        (float(tl[0]), float(tl[1])),
        (float(tr[0]), float(tr[1])),
        (float(br[0]), float(br[1])),
        (float(bl[0]), float(bl[1])),
    )


def check_manual_corners(corners: Corners) -> str | None:
    """Why four hand-picked corners (fractions of the frame) can't be a board, or ``None``.

    The corners must be inside the frame, go top-left, top-right, bottom-right, bottom-left
    (clockwise on screen), form a convex quadrilateral and enclose at least
    :data:`MIN_MANUAL_FRACTION` of it.
    """
    pts = np.array(corners, dtype=np.float64)
    if pts.shape != (4, 2) or not np.all(np.isfinite(pts)):
        return "expected four (x, y) corners"
    if np.any(pts < 0.0) or np.any(pts > 1.0):
        return "every corner must be inside the photo"
    sides = [pts[(i + 1) % 4] - pts[i] for i in range(4)]
    crosses = [
        float(sides[i][0] * sides[(i + 1) % 4][1] - sides[i][1] * sides[(i + 1) % 4][0])
        for i in range(4)
    ]
    # Top-left, top-right, bottom-right, bottom-left turns clockwise on screen (y points down).
    if not all(c > 0 for c in crosses):
        return (
            "the corners must go top-left, top-right, bottom-right, bottom-left and form a "
            "convex shape (no crossed or folded sides)"
        )
    area = 0.5 * abs(
        sum(pts[i, 0] * pts[(i + 1) % 4, 1] - pts[(i + 1) % 4, 0] * pts[i, 1] for i in range(4))
    )
    if area < MIN_MANUAL_FRACTION:
        return f"the outline covers only {area:.1%} of the photo; that looks like a mis-click"
    return None


def format_corners(corners: Corners) -> str:
    """``WBCAL_BOARD_CORNERS`` text: eight comma-separated fractions, x then y per corner."""
    return ",".join(f"{v:.4f}" for point in corners for v in point)


def _to_quad(contour: npt.NDArray[np.int32]) -> npt.NDArray[np.floating] | None:
    hull = cv2.convexHull(contour)
    perimeter = cv2.arcLength(hull, closed=True)
    for factor in (0.01, 0.02, 0.03, 0.05, 0.08):
        approx = cv2.approxPolyDP(hull, factor * perimeter, closed=True)
        if len(approx) == 4:
            return np.asarray(approx, dtype=np.float64).reshape(4, 2)
    # Rounded or clipped corners: fall back to the tightest rotated rectangle.
    box = cv2.boxPoints(cv2.minAreaRect(hull))
    return np.asarray(box, dtype=np.float64)


def _bleeds_into_background(blob: npt.NDArray[np.uint8], share: float = 0.3) -> bool:
    """True if the bright blob runs along two or more frame edges.

    That happens when the wall behind the board is as bright as the board (a white board on a
    white wall), so the blob's outline is the photo's edge rather than the board's. Cropping to
    it could cut writing off, so detection gives up and the caller falls back to the full frame.
    """
    edges = (blob[0, :], blob[-1, :], blob[:, 0], blob[:, -1])
    touching = sum(1 for edge in edges if np.count_nonzero(edge) > share * edge.size)
    return touching >= 2


def find_board(image: ImageArray) -> BoardRegion | None:
    """Return the largest bright quadrilateral in ``image``, or ``None`` if there isn't one.

    Returns ``None`` when the board can't be told apart from its background; callers then use
    the manual crop or the whole frame (see :func:`resolve_region`).
    """
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    scale = 800.0 / max(height, width)
    small = (
        cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if scale < 1
        else gray
    )
    small = cv2.GaussianBlur(small, (5, 5), 0)
    _, bright = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Bridge grid lines and writing so the surface is one blob, then drop thin bright bits.
    size = max(5, round(min(small.shape[:2]) * 0.03) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, kernel)
    bright = cv2.morphologyEx(bright, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best) < MIN_BOARD_FRACTION * small.shape[0] * small.shape[1]:
        return None
    blob = np.zeros_like(bright)
    cv2.drawContours(blob, [best], -1, 255, thickness=cv2.FILLED)
    if _bleeds_into_background(np.asarray(blob, dtype=np.uint8)):
        return None
    quad = _to_quad(np.asarray(best, dtype=np.int32))
    if quad is None:  # pragma: no cover - _to_quad always returns a box
        return None
    quad = quad / (scale if scale < 1 else 1.0)
    quad[:, 0] = np.clip(quad[:, 0], 0, width)
    quad[:, 1] = np.clip(quad[:, 1], 0, height)
    return BoardRegion(corners=order_corners(quad), source=RegionSource.DETECTED)


def resolve_region(
    image: ImageArray,
    manual_crop: tuple[int, int, int, int] | None = None,
    manual_corners: Corners | None = None,
) -> BoardRegion:
    """Pick the board region.

    In order: the hand-picked corners (``WBCAL_BOARD_CORNERS``), the manual crop
    (``WBCAL_BOARD_CROP``), detection, and finally the whole frame.
    """
    if manual_corners is not None:
        height, width = image.shape[:2]
        return BoardRegion.from_fractions(manual_corners, width, height)
    if manual_crop is not None:
        return BoardRegion.from_crop(manual_crop)
    found = find_board(image)
    if found is not None:
        return found
    height, width = image.shape[:2]
    return BoardRegion.full_frame(width, height)


def warp_board(image: ImageArray, region: BoardRegion, width: int) -> ImageArray:
    """Crop and rectify the board to a ``width``-pixel-wide image."""
    out_w, out_h = region.output_size(width)
    dst = np.array([(0, 0), (out_w, 0), (out_w, out_h), (0, out_h)], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(region.as_array(), dst)
    warped = cv2.warpPerspective(
        image, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    return np.asarray(warped, dtype=np.uint8)


def quad_iou(a: BoardRegion, b: BoardRegion, width: int, height: int) -> float:
    """Intersection over union of two regions, rasterised on a ``width x height`` canvas."""
    mask_a = np.zeros((height, width), dtype=np.uint8)
    mask_b = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(mask_a, [np.round(a.as_array()).astype(np.int32)], 1)
    cv2.fillPoly(mask_b, [np.round(b.as_array()).astype(np.int32)], 1)
    inter = int(np.count_nonzero(mask_a & mask_b))
    union = int(np.count_nonzero(mask_a | mask_b))
    return inter / union if union else 0.0


def draw_region(image: ImageArray, region: BoardRegion) -> ImageArray:
    """A copy of ``image`` with the region outlined (for ``wbcal calibrate`` and ``detect``)."""
    out = image.copy()
    pts = np.round(region.as_array()).astype(np.int32)
    thickness = max(2, round(max(image.shape[:2]) / 300))
    cv2.polylines(out, [pts], isClosed=True, color=(0, 200, 0), thickness=thickness)
    return out
