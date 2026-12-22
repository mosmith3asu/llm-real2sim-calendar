from __future__ import annotations

import cv2
import numpy as np
import pytest

from wbcal.config import Sensitivity, Settings
from wbcal.vision.board import BoardRegion
from wbcal.vision.detector import (
    PRESETS,
    ChangeDetector,
    DetectorParams,
    Reason,
    align_reference,
    normalize_board,
    params_for,
    params_from_settings,
)
from wbcal.vision.frames import Frame


def _board(width: int = 640, height: int = 480) -> np.ndarray:
    image = np.full((height, width, 3), 235, dtype=np.uint8)
    image[::60, :] = 30
    image[:, ::80] = 30
    return image


def _frames(images: list[np.ndarray], fps: float = 1.0) -> list[Frame]:
    return [Frame(image=img, timestamp=i / fps, index=i) for i, img in enumerate(images)]


FAST = DetectorParams(pixel_threshold=25, min_changed_area=0.001, stable_seconds=3)


def _run(images: list[np.ndarray], params: DetectorParams = FAST) -> list[Reason]:
    detector = ChangeDetector(params)
    return [detector.update(f).reason for f in _frames(images)]


def test_presets_get_more_sensitive() -> None:
    low, medium, high = (PRESETS[s] for s in Sensitivity)
    assert low.min_changed_area > medium.min_changed_area > high.min_changed_area
    assert low.stable_seconds > medium.stable_seconds > high.stable_seconds
    assert low.pixel_threshold >= medium.pixel_threshold >= high.pixel_threshold


def test_overrides_replace_single_values() -> None:
    params = params_for(Sensitivity.LOW, stable_seconds=5)
    assert params.stable_seconds == 5
    assert params.min_changed_area == PRESETS[Sensitivity.LOW].min_changed_area


def test_params_from_settings() -> None:
    settings = Settings(_env_file=None, sensitivity=Sensitivity.HIGH, pixel_threshold=12)
    params = params_from_settings(settings)
    assert params.pixel_threshold == 12
    assert params.stable_seconds == PRESETS[Sensitivity.HIGH].stable_seconds


def test_normalization_cancels_lighting() -> None:
    board = _board()
    dim = (board.astype(np.float32) * 0.55).astype(np.uint8)
    ramp = np.linspace(1.0, 0.6, board.shape[1], dtype=np.float32)[None, :, None]
    sun = (board.astype(np.float32) * ramp).astype(np.uint8)
    base = normalize_board(board).astype(int)
    for variant in (dim, sun):
        diff = np.abs(normalize_board(variant).astype(int) - base)
        assert np.percentile(diff, 99.5) < 15


def test_light_marker_colours_stand_out() -> None:
    board = _board()
    board[200:204, 100:300] = (40, 120, 230)  # orange marker (BGR): pale in plain grayscale
    norm = normalize_board(board)
    assert norm[202, 200] < 80


def test_first_stable_frame_is_the_initial_read() -> None:
    reasons = _run([_board()] * 6)
    assert reasons[:3] == [Reason.SETTLING] * 3
    assert reasons[3] is Reason.INITIAL
    assert reasons[4:] == [Reason.NO_CHANGE] * 2


def test_a_new_word_fires_once_after_the_scene_settles() -> None:
    before = _board()
    after = before.copy()
    after[100:118, 200:290] = 20
    reasons = _run([before] * 4 + [after] * 6)
    assert reasons.count(Reason.CHANGE) == 1
    assert reasons[4] is Reason.MOTION
    assert reasons[7] is Reason.CHANGE  # still for stable_seconds (3 s) after the motion


def test_a_change_below_the_area_threshold_does_not_fire() -> None:
    before = _board()
    after = before.copy()
    after[100:103, 200:203] = 20
    params = DetectorParams(pixel_threshold=25, min_changed_area=0.05, stable_seconds=3)
    reasons = _run([before] * 4 + [after] * 6, params)
    assert Reason.CHANGE not in reasons


def test_a_person_standing_still_blocks_the_read() -> None:
    board = _board()
    person = board.copy()
    person[150:480, 250:400] = 50
    reasons = _run([board] * 4 + [person] * 8 + [board] * 5)
    assert Reason.OCCLUDED in reasons
    assert Reason.CHANGE not in reasons


def test_decision_carries_crop_and_mask() -> None:
    detector = ChangeDetector(FAST, BoardRegion.from_crop((0, 0, 320, 240)))
    decision = detector.update(Frame(image=_board(), timestamp=0.0, index=0))
    assert decision.board.shape == (480, 640, 3)
    assert decision.change_mask.shape == (480, 640)
    assert not decision.fire
    assert "settling" in decision.summary()


@pytest.mark.parametrize("reason", list(Reason))
def test_only_initial_and_change_fire(reason: Reason) -> None:
    assert reason.fires is (reason in {Reason.INITIAL, Reason.CHANGE})


def _written_board() -> np.ndarray:
    """A grid with some writing, so the picture has detail for the alignment to hold on to."""
    board = _board()
    for i in range(6):
        board[80 + 60 * i : 98 + 60 * i, 100 + 80 * i : 140 + 80 * i] = (30, 30, 200)
    return board


def _refocused(image: np.ndarray, scale: float = 1.004, shift: float = 1.0) -> np.ndarray:
    """The same scene after the lens moved: slightly bigger, about 1-2 px off at the edges."""
    h, w = image.shape[:2]
    matrix = np.float32([[scale, 0, shift - w * (scale - 1) / 2], [0, scale, -h * (scale - 1) / 2]])
    return cv2.warpAffine(image, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)


def test_a_refocused_camera_is_not_a_change() -> None:
    board = _written_board()
    reasons = _run([board] * 4 + [_refocused(board)] * 6)
    assert Reason.CHANGE not in reasons
    assert reasons[-1] is Reason.NO_CHANGE


def test_only_the_new_note_is_marked_after_a_refocus() -> None:
    before = _written_board()
    after = before.copy()
    after[310:350, 330:390] = (60, 230, 240)  # a yellow sticky note
    detector = ChangeDetector(FAST)
    decisions = [detector.update(f) for f in _frames([before] * 4 + [_refocused(after)] * 6)]
    fired = [d for d in decisions if d.reason is Reason.CHANGE]
    assert len(fired) == 1
    mask = fired[0].change_mask.copy()
    assert mask[330, 360] == 255
    mask[295:365, 315:405] = 0  # the note and its grown edge
    assert not mask.any()


def test_a_moved_camera_is_not_aligned_away() -> None:
    board = normalize_board(_written_board())
    moved = np.roll(board, 25, axis=1)
    assert align_reference(board, moved) is None


def test_an_unrelated_picture_is_not_aligned() -> None:
    blank = np.full((480, 640), 200, dtype=np.uint8)
    assert align_reference(blank, normalize_board(_written_board())) is None
