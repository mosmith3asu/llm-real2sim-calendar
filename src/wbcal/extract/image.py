"""Preprocess a board photo for Claude (docs/extraction.md, step 1).

Fix the orientation, crop to the board when it can be found (never required: the whole frame is
used otherwise), shrink the long edge to the API's working size, apply the tuned image filters
(``wbcal.vision.filters``; all off unless ``wbcal filters tune`` saved some), and encode as
JPEG. Colour is kept because colour is information (R3). The SHA-256 of the encoded bytes
identifies the image for the reading cache and the recorded fixtures.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from wbcal.vision.board import Corners, RegionSource, resolve_region, warp_board
from wbcal.vision.filters import ImageFilters, apply_filters
from wbcal.vision.frames import ImageArray

MAX_LONG_EDGE = 1568
"""Pixels. Larger images are scaled down by the API anyway, so sending more only adds upload."""
JPEG_QUALITY = 90


@dataclass(frozen=True)
class BoardImage:
    """An image ready to send: JPEG bytes and their hash."""

    data: bytes
    width: int
    height: int
    cropped: bool
    """True if the board was found and the photo cropped to it."""
    media_type: str = "image/jpeg"
    filters: str = ""
    """The image filters applied (``ImageFilters.describe()``), empty when none were."""

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def load_photo(path: Path) -> ImageArray:
    """Read a photo as a BGR array with its EXIF orientation applied."""
    with Image.open(path) as img:
        upright = ImageOps.exif_transpose(img).convert("RGB")
        rgb = np.asarray(upright, dtype=np.uint8)
    return np.ascontiguousarray(rgb[:, :, ::-1])


def prepare_image(
    image: ImageArray | Path,
    *,
    crop: tuple[int, int, int, int] | None = None,
    corners: Corners | None = None,
    find_board: bool = True,
    max_long_edge: int = MAX_LONG_EDGE,
    filters: ImageFilters | None = None,
) -> BoardImage:
    """Turn a camera frame (BGR array) or photo file into a :class:`BoardImage`.

    ``corners`` are the hand-picked ``WBCAL_BOARD_CORNERS`` (fractions of the frame) and win over
    ``crop``, the manual ``WBCAL_BOARD_CROP``. With ``find_board=False`` and neither set, the
    whole frame is sent.
    ``filters`` are applied to the working-size image; ``None`` or all-off leaves it untouched,
    so the bytes (and the hash recorded fixtures are keyed on) do not change.
    """
    frame = load_photo(image) if isinstance(image, Path) else image
    cropped = False
    if corners is not None or crop is not None or find_board:
        region = resolve_region(frame, crop, corners)
        if region.source is not RegionSource.FULL_FRAME:
            _, _, w, _ = region.bounding_crop()
            frame = warp_board(frame, region, max(w, 1))
            cropped = True
    height, width = frame.shape[:2]
    scale = min(1.0, max_long_edge / max(height, width))
    if scale < 1.0:
        width, height = max(1, round(width * scale)), max(1, round(height * scale))
        frame = np.asarray(
            cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA), dtype=np.uint8
        )
    applied = ""
    if filters is not None and not filters.is_identity:
        frame = apply_filters(frame, filters)
        applied = filters.describe()
    rgb = Image.fromarray(np.ascontiguousarray(frame[:, :, ::-1]))
    buffer = io.BytesIO()
    rgb.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return BoardImage(
        data=buffer.getvalue(), width=width, height=height, cropped=cropped, filters=applied
    )
