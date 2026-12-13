"""Hand-picked board corners: ``WBCAL_BOARD_CORNERS``, the click page and ``wbcal board``."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from wbcal.cli import app
from wbcal.config import load_settings
from wbcal.envfile import read_value
from wbcal.extract.image import prepare_image
from wbcal.vision.board import (
    BoardRegion,
    Corners,
    RegionSource,
    check_manual_corners,
    format_corners,
    resolve_region,
)
from wbcal.vision.corner_picker import CornerPicker, parse_corners
from wbcal.vision.frames import read_image

pytestmark = pytest.mark.unit

runner = CliRunner()
REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "tests" / "data" / "real" / "sample_board_2026-11.jpg"
BOX: Corners = ((0.1, 0.2), (0.9, 0.15), (0.85, 0.8), (0.12, 0.85))


def flat(corners: object) -> list[float]:
    """Corners as a flat list, for ``pytest.approx`` (which doesn't take nested tuples)."""
    assert corners is not None
    return [float(v) for point in corners for v in point]  # type: ignore[attr-defined]


def test_corners_win_over_crop_and_scale_with_the_frame() -> None:
    small = np.zeros((100, 200, 3), dtype=np.uint8)
    big = np.zeros((400, 800, 3), dtype=np.uint8)
    region = resolve_region(small, (10, 20, 30, 40), BOX)
    assert region.source is RegionSource.MANUAL
    assert region.corners[0] == pytest.approx((20.0, 20.0))
    assert resolve_region(big, None, BOX).corners[2] == pytest.approx((680.0, 320.0))
    assert flat(region.to_fractions(200, 100)) == pytest.approx(flat(BOX))


def test_sample_photo_uses_corners_instead_of_the_full_frame() -> None:
    """The sample board blends into a white wall; saved corners make it crop anyway."""
    image = read_image(SAMPLE)
    assert resolve_region(image).source is RegionSource.FULL_FRAME
    assert resolve_region(image, manual_corners=BOX).source is RegionSource.MANUAL
    plain = prepare_image(SAMPLE)
    picked = prepare_image(SAMPLE, corners=BOX)
    assert not plain.cropped
    assert picked.cropped


def test_live_reads_without_board_finding_still_use_corners() -> None:
    image = np.full((120, 160, 3), 255, dtype=np.uint8)
    assert not prepare_image(image, find_board=False).cropped
    assert prepare_image(image, find_board=False, corners=BOX).cropped


@pytest.mark.parametrize(
    ("corners", "problem"),
    [
        (BOX, None),
        (((0.1, 0.1), (1.2, 0.1), (0.9, 0.9), (0.1, 0.9)), "inside"),
        (((0.1, 0.1), (0.9, 0.9), (0.9, 0.1), (0.1, 0.9)), "convex"),  # crossed sides
        (((0.1, 0.1), (0.1, 0.9), (0.9, 0.9), (0.9, 0.1)), "top-left"),  # anticlockwise
        (((0.5, 0.5), (0.55, 0.5), (0.55, 0.55), (0.5, 0.55)), "mis-click"),
    ],
)
def test_check_manual_corners(corners: Corners, problem: str | None) -> None:
    found = check_manual_corners(corners)
    if problem is None:
        assert found is None
    else:
        assert found is not None
        assert problem in found


def test_clicks_in_any_order_are_sorted() -> None:
    shuffled = [list(BOX[2]), list(BOX[0]), list(BOX[3]), list(BOX[1])]
    assert flat(parse_corners({"corners": shuffled}, 1000, 800)) == pytest.approx(flat(BOX))
    with pytest.raises(ValueError, match="four"):
        parse_corners({"corners": shuffled[:3]}, 1000, 800)


def test_settings_parse_board_corners(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WBCAL_BOARD_CORNERS", format_corners(BOX))
    assert flat(load_settings(env_file=None).board_corners) == pytest.approx(flat(BOX))


@pytest.mark.parametrize("value", ["0.1,0.2,0.3", "a,b,c,d,e,f,g,h", "0,0,1,0,1,1,0,1.5"])
def test_settings_reject_bad_board_corners(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("WBCAL_BOARD_CORNERS", value)
    with pytest.raises(ValueError, match="board select"):
        load_settings(env_file=None)


def test_board_corners_are_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WBCAL_BOARD_CORNERS", raising=False)
    assert load_settings(env_file=None).board_corners is None


def _post(url: str, body: object) -> tuple[int, dict[str, object]]:
    request = urllib.request.Request(  # noqa: S310 - a local test server
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_picker_page_round_trip() -> None:
    image = np.full((300, 400, 3), 200, dtype=np.uint8)
    picker = CornerPicker(image, host="127.0.0.1", port=0, initial=BOX, token="t0k")
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(picker.serve()), daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{picker.port}/t0k/"
    with urllib.request.urlopen(base, timeout=5) as page:
        html = page.read().decode()
    assert '"initial": [[0.1, 0.2]' in html
    assert "__CONFIG__" not in html
    with urllib.request.urlopen(base + "photo.jpg", timeout=5) as photo:  # noqa: S310
        assert photo.read()[:2] == b"\xff\xd8"
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(f"http://127.0.0.1:{picker.port}/wrong/", timeout=5)
    status, body = _post(base + "corners", {"corners": [[0.5, 0.5]] * 4})
    assert status == 400
    assert "error" in body
    status, _ = _post(base + "corners", {"corners": [list(p) for p in BOX]})
    assert status == 200
    thread.join(timeout=5)
    assert not thread.is_alive()
    picked = result[0]
    assert flat(getattr(picked, "corners", None)) == pytest.approx(flat(BOX))


def test_picker_cancel() -> None:
    picker = CornerPicker(np.zeros((50, 50, 3), dtype=np.uint8), host="127.0.0.1", port=0)
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(picker.serve()), daemon=True)
    thread.start()
    status, _ = _post(f"http://127.0.0.1:{picker.port}{picker.path}cancel", {})
    assert status == 200
    thread.join(timeout=5)
    assert getattr(result[0], "cancelled", False)


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text(f"WBCAL_STATE_DIR={tmp_path / 'state'}\nWBCAL_BOARD_CORNERS=\n")
    return path


def test_cli_select_saves_corners_and_clear_removes_them(env_file: Path) -> None:
    image = read_image(SAMPLE)
    height, width = image.shape[:2]
    pixels = ",".join(f"{v:.1f}" for x, y in BOX for v in (x * width, y * height))
    preview = env_file.parent / "preview.jpg"
    result = runner.invoke(
        app,
        [
            "board",
            "select",
            str(SAMPLE),
            "--corners",
            pixels,
            "--preview",
            str(preview),
            "--env-file",
            str(env_file),
        ],
    )
    assert result.exit_code == 0, result.output
    assert preview.is_file()
    saved = read_value(env_file, "WBCAL_BOARD_CORNERS")
    assert saved is not None
    settings = load_settings(env_file)
    assert flat(settings.board_corners) == pytest.approx(flat(BOX), abs=1e-3)
    region = BoardRegion.from_fractions(BOX, width, height)
    got = resolve_region(image, None, settings.board_corners).corners
    assert flat(got) == pytest.approx(flat(region.corners), abs=2.0)

    shown = runner.invoke(app, ["board", "show", str(SAMPLE), "--env-file", str(env_file)])
    assert shown.exit_code == 0, shown.output
    assert "Hand-picked corners" in shown.output

    cleared = runner.invoke(app, ["board", "clear", "--env-file", str(env_file)])
    assert cleared.exit_code == 0, cleared.output
    assert read_value(env_file, "WBCAL_BOARD_CORNERS") is None
    assert load_settings(env_file).board_corners is None


def test_cli_select_rejects_bad_pixel_corners(env_file: Path) -> None:
    result = runner.invoke(
        app,
        ["board", "select", str(SAMPLE), "--corners", "1,2,3", "--env-file", str(env_file)],
    )
    assert result.exit_code != 0
    assert read_value(env_file, "WBCAL_BOARD_CORNERS") is None
