"""Credit-saving change detection (docs/implementation-plan.md, section 3; spec C1).

The detector's only job is to say "read the board now" once per real edit, and never for a
person walking past, someone standing in front while writing, or a lighting change. Each frame:

1. Crop and rectify the board, grayscale, blur, and divide by a coarse estimate of the
   lighting (a max filter removes ink, a wide blur keeps only the illumination). This
   normalizes lights on/off and sun gradients out.
2. Motion: compare to the previous frame. Any real motion resets the stillness timer.
3. Occlusion: a large, solid, dark blob that isn't on the reference (a person) blocks firing.
4. Change: compare to the last frame that was *sent to Claude*. Changed pixels above
   ``pixel_threshold``, cleaned with a morphological open, then grown into regions; the
   changed area is the share of the board those regions cover. When a still frame looks
   changed, the last-read frame is first lined up with it: a camera that refocuses moves the
   picture by a pixel or two, which would otherwise light up every grid line (ADR 0013).
5. Fire when the scene has been still for ``stable_seconds`` and the changed area is at least
   ``min_changed_area``. The first stable frame fires too (reason ``initial``), so the app
   reads the board once at start-up.

Rate limits (spec C3) and the monthly budget (spec C4) are applied after the detector.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

import cv2
import numpy as np
import numpy.typing as npt

from wbcal.config import Sensitivity, Settings
from wbcal.vision.board import BoardRegion, warp_board
from wbcal.vision.frames import Frame, ImageArray

WORK_WIDTH = 640
"""Boards are compared at this width, whatever the camera resolution."""
WHITE_LEVEL = 200.0
"""A clean board's brightness after lighting normalization."""
MAX_ALIGN_SHIFT = 0.01
"""Largest corner movement (share of the board width) that counts as camera drift. A bigger one
means the alignment latched on to something else, or the camera was moved, so it isn't used."""
_ALIGN_CRITERIA = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5)


@dataclass(frozen=True, slots=True)
class DetectorParams:
    """Tunable values. The first three come from the sensitivity preset unless overridden."""

    pixel_threshold: int
    """Grey-level difference (0-255, after normalization) that counts as a changed pixel."""
    min_changed_area: float
    """Share of the board (0-1) that must change before Claude is called."""
    stable_seconds: float
    """How long the scene must be still before a change counts."""
    motion_area: float = 0.0005
    """Share of the board moving between two frames that counts as motion."""
    occlusion_area: float = 0.01
    """Share of the board covered by a new solid dark blob that counts as someone in front."""
    region_grow: float = 0.012
    """Changed pixels are grown by this share of the board width, so a word counts by its area."""


PRESETS: dict[Sensitivity, DetectorParams] = {
    Sensitivity.LOW: DetectorParams(pixel_threshold=30, min_changed_area=0.0020, stable_seconds=30),
    Sensitivity.MEDIUM: DetectorParams(
        pixel_threshold=25, min_changed_area=0.0010, stable_seconds=15
    ),
    Sensitivity.HIGH: DetectorParams(pixel_threshold=20, min_changed_area=0.0004, stable_seconds=8),
}
"""Measured on the synthetic scenarios with ``wbcal tune`` (docs/vision.md): a new word or a
short event changes about 0.4-0.5% of the board, a sticky note 0.6%, erasing a short event
0.3-0.4%, and one digit 0.08%. Sensor noise, people and lighting changes leave 0%. ``low``
skips single digits and very short words; ``high`` keeps a 2x margin under one digit."""


def params_for(
    sensitivity: Sensitivity,
    *,
    pixel_threshold: int | None = None,
    min_changed_area: float | None = None,
    stable_seconds: float | None = None,
) -> DetectorParams:
    """A preset with any individual overrides applied."""
    params = PRESETS[sensitivity]
    if pixel_threshold is not None:
        params = replace(params, pixel_threshold=pixel_threshold)
    if min_changed_area is not None:
        params = replace(params, min_changed_area=min_changed_area)
    if stable_seconds is not None:
        params = replace(params, stable_seconds=stable_seconds)
    return params


def params_from_settings(settings: Settings) -> DetectorParams:
    """The ``WBCAL_SENSITIVITY`` preset with any ``WBCAL_PIXEL_THRESHOLD``,
    ``WBCAL_MIN_CHANGED_AREA`` or ``WBCAL_STABLE_SECONDS`` override applied."""
    return params_for(
        settings.sensitivity,
        pixel_threshold=settings.pixel_threshold,
        min_changed_area=settings.min_changed_area,
        stable_seconds=settings.stable_seconds,
    )


class Reason(StrEnum):
    """Why the detector did or didn't fire on a frame."""

    INITIAL = "initial"
    CHANGE = "change"
    MOTION = "motion"
    OCCLUDED = "occluded"
    SETTLING = "settling"
    NO_CHANGE = "no_change"

    @property
    def fires(self) -> bool:
        return self in {Reason.INITIAL, Reason.CHANGE}


@dataclass(frozen=True, slots=True)
class Decision:
    """The detector's verdict on one frame, with what it saw (for ``wbcal detect``)."""

    timestamp: float
    index: int
    reason: Reason
    changed_area: float
    motion_area: float
    occluded_area: float
    still_for: float
    board: ImageArray
    """The rectified board crop in colour at the working width (Claude gets ``full_board``)."""
    change_mask: npt.NDArray[np.uint8]
    """255 where the board differs from the last frame sent to Claude."""

    @property
    def fire(self) -> bool:
        return self.reason.fires

    def summary(self) -> str:
        return (
            f"t={self.timestamp:7.1f}s  {self.reason.value:<9}  changed={self.changed_area:6.2%}"
            f"  motion={self.motion_area:6.2%}  occluded={self.occluded_area:6.2%}"
            f"  still={self.still_for:5.1f}s"
        )


def normalize_board(board: ImageArray) -> npt.NDArray[np.uint8]:
    """Darkest channel, blur, and divide out the lighting so a clean board reads ``WHITE_LEVEL``.

    The darkest of the three colour channels is used instead of plain grayscale because light
    marker colours (orange, yellow, pink) barely differ from white in grayscale but are dark in
    at least one channel; white stays bright in all three.
    """
    if board.ndim == 3:
        blue, green, red = cv2.split(board)
        gray = cv2.min(cv2.min(blue, green), red)
    else:
        gray = board
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    h, w = gray.shape[:2]
    small_w = 80
    small = cv2.resize(
        gray, (small_w, max(1, round(h * small_w / w))), interpolation=cv2.INTER_AREA
    )
    # Max filter removes ink and thin lines, leaving the white surface; blur gives the lighting.
    background = cv2.dilate(small, np.ones((7, 7), np.uint8))
    background = cv2.GaussianBlur(background, (0, 0), 3)
    background = cv2.resize(background, (w, h), interpolation=cv2.INTER_LINEAR)
    norm = gray.astype(np.float32) * WHITE_LEVEL / np.maximum(background.astype(np.float32), 1.0)
    return np.clip(norm, 0, 255).astype(np.uint8)


def _changed(
    a: npt.NDArray[np.uint8], b: npt.NDArray[np.uint8], threshold: int
) -> npt.NDArray[np.uint8]:
    diff = cv2.absdiff(a, b)
    _, mask = cv2.threshold(diff, threshold, 255, cv2.THRESH_BINARY)
    return np.asarray(
        cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), dtype=np.uint8
    )


def align_reference(
    reference: npt.NDArray[np.uint8], current: npt.NDArray[np.uint8]
) -> npt.NDArray[np.uint8] | None:
    """``reference`` warped by the small camera drift since it was taken, to sit on ``current``.

    ``None`` when no small drift explains the difference (see :data:`MAX_ALIGN_SHIFT`). Only the
    whole picture is moved, so writing that was added, erased or moved still shows up.
    """
    h, w = current.shape[:2]
    # The search runs at half size: 4x less work on a Pi, and still accurate to well under 1 px.
    size = (w // 2, h // 2)
    small_current = cv2.resize(current, size, interpolation=cv2.INTER_AREA)
    small_reference = cv2.resize(reference, size, interpolation=cv2.INTER_AREA)
    try:
        _, found = cv2.findTransformECC(
            small_current,
            small_reference,
            np.eye(3, dtype=np.float32),
            cv2.MOTION_HOMOGRAPHY,
            _ALIGN_CRITERIA,
        )
    except cv2.error:  # raised when the two images don't correlate
        return None
    up = np.diag([w / size[0], h / size[1], 1.0])
    warp = np.asarray(up @ found @ np.linalg.inv(up), dtype=np.float32)
    corners = np.array([[[0, 0], [w, 0], [w, h], [0, h]]], dtype=np.float32)
    shift = float(np.abs(cv2.perspectiveTransform(corners, warp) - corners).max())
    if not shift <= MAX_ALIGN_SHIFT * w:  # also rejects NaN
        return None
    flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    aligned = cv2.warpPerspective(
        reference, warp, (w, h), flags=flags, borderMode=cv2.BORDER_REPLICATE
    )
    return np.asarray(aligned, dtype=np.uint8)


def _dark_blobs(norm: npt.NDArray[np.uint8]) -> npt.NDArray[np.uint8]:
    """Solid dark areas wider than a marker stroke (a person, not writing or a sticky note)."""
    _, dark = cv2.threshold(norm, int(WHITE_LEVEL * 0.3), 255, cv2.THRESH_BINARY_INV)
    size = max(9, round(norm.shape[1] * 0.025) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    return np.asarray(cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel), dtype=np.uint8)


class ChangeDetector:
    """Decides, frame by frame, when the board has changed enough to read it again."""

    def __init__(self, params: DetectorParams, region: BoardRegion | None = None) -> None:
        self.params = params
        self.region = region
        self._reference: npt.NDArray[np.uint8] | None = None
        self._reference_dark: npt.NDArray[np.uint8] | None = None
        self._previous: npt.NDArray[np.uint8] | None = None
        self._still_since: float | None = None
        self._grow: npt.NDArray[np.uint8] | None = None

    @property
    def has_reference(self) -> bool:
        return self._reference is not None

    def crop(self, image: ImageArray) -> ImageArray:
        if self.region is None:
            h, w = image.shape[:2]
            return np.asarray(
                cv2.resize(
                    image, (WORK_WIDTH, round(h * WORK_WIDTH / w)), interpolation=cv2.INTER_AREA
                ),
                dtype=np.uint8,
            )
        return warp_board(image, self.region, WORK_WIDTH)

    def full_board(self, image: ImageArray) -> ImageArray:
        """The board at the camera's resolution, for Claude (``crop`` is the small working copy).

        The same region as the detector uses, warped at its own pixel width instead of
        ``WORK_WIDTH``; with no region the whole frame. ``prepare_image`` then caps the size.
        """
        if self.region is None:
            return image
        _, _, width, _ = self.region.bounding_crop()
        return warp_board(image, self.region, max(width, 1))

    def _grow_kernel(self) -> npt.NDArray[np.uint8]:
        if self._grow is None:
            size = max(3, round(WORK_WIDTH * self.params.region_grow) | 1)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
            self._grow = np.asarray(kernel, dtype=np.uint8)
        return self._grow

    def _change(
        self, norm: npt.NDArray[np.uint8], reference: npt.NDArray[np.uint8]
    ) -> tuple[npt.NDArray[np.uint8], float]:
        """The grown change mask against ``reference`` and the share of the board it covers."""
        raw = _changed(norm, reference, self.params.pixel_threshold)
        mask = np.asarray(cv2.dilate(raw, self._grow_kernel()), dtype=np.uint8)
        return mask, float(np.count_nonzero(mask)) / float(norm.size)

    def update(self, frame: Frame) -> Decision:
        """Process one frame and return the decision for it."""
        p = self.params
        board = self.crop(frame.image)
        norm = normalize_board(board)
        total = float(norm.size)

        if self._previous is None or self._previous.shape != norm.shape:
            motion_area = 0.0
        else:
            motion_area = (
                float(np.count_nonzero(_changed(norm, self._previous, p.pixel_threshold))) / total
            )
        self._previous = norm
        if self._still_since is None or motion_area > p.motion_area:
            self._still_since = frame.timestamp
        still_for = frame.timestamp - self._still_since

        grow = self._grow_kernel()
        dark = _dark_blobs(norm)
        if self._reference_dark is not None and self._reference_dark.shape == dark.shape:
            known = np.asarray(cv2.dilate(self._reference_dark, grow), dtype=np.uint8)
            dark = np.asarray(cv2.bitwise_and(dark, cv2.bitwise_not(known)), dtype=np.uint8)
        occluded_area = float(np.count_nonzero(dark)) / total

        if self._reference is None or self._reference.shape != norm.shape:
            mask = np.full(norm.shape, 255, dtype=np.uint8)
            changed_area = 1.0
        else:
            mask, changed_area = self._change(norm, self._reference)
            still = motion_area <= p.motion_area and occluded_area <= p.occlusion_area
            if still and changed_area >= p.min_changed_area:
                aligned = align_reference(self._reference, norm)
                if aligned is not None:
                    aligned_mask, aligned_area = self._change(norm, aligned)
                    if aligned_area < changed_area:
                        mask, changed_area = aligned_mask, aligned_area

        if motion_area > p.motion_area:
            reason = Reason.MOTION
        elif occluded_area > p.occlusion_area:
            reason = Reason.OCCLUDED
        elif still_for < p.stable_seconds:
            reason = Reason.SETTLING
        elif self._reference is None:
            reason = Reason.INITIAL
        elif changed_area >= p.min_changed_area:
            reason = Reason.CHANGE
        else:
            reason = Reason.NO_CHANGE

        if reason.fires:
            self._reference = norm
            self._reference_dark = _dark_blobs(norm)
        return Decision(
            timestamp=frame.timestamp,
            index=frame.index,
            reason=reason,
            changed_area=changed_area,
            motion_area=motion_area,
            occluded_area=occluded_area,
            still_for=still_for,
            board=board,
            change_mask=mask,
        )
