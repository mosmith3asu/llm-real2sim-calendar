"""Finding a drawn calendar grid's ruled lines, so overlays sit on the real cells."""

from __future__ import annotations

import io
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from tests.extract_helpers import good_reading
from wbcal.cli import app
from wbcal.extract.image import prepare_image
from wbcal.synth.board import design_board, render_board
from wbcal.vision.gridlines import GridLines, find_grid_lines
from wbcal.vision.overlay import draw_reading

SYNTHETIC = Path(__file__).resolve().parents[1] / "data" / "synthetic"
runner = CliRunner()


def _expected(design_grid: tuple[int, int, int, int], rows: int, sx: float, sy: float) -> GridLines:
    x0, y0, x1, y1 = design_grid
    return GridLines(
        tuple(round((x0 + c * (x1 - x0) / 7) * sx) for c in range(8)),
        tuple(round((y0 + r * (y1 - y0) / rows) * sy) for r in range(rows + 1)),
    )


def _error(found: GridLines, expected: GridLines) -> int:
    return max(
        max(abs(a - b) for a, b in zip(found.xs, expected.xs, strict=True)),
        max(abs(a - b) for a, b in zip(found.ys, expected.ys, strict=True)),
    )


def _bgr(image: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)


def ruled_board(
    rows: int = 2, *, header: int = 60, strip: int = 120, size: tuple[int, int] = (900, 560)
) -> tuple[np.ndarray, GridLines]:
    """A white board with a weekday header band, a month-label strip and a ruled grid."""
    w, h = size
    image = np.full((h, w, 3), 235, dtype=np.uint8)
    grid = GridLines.even(10, header, w - strip - 10, h - header - 10, rows, 7)
    for x in grid.xs:
        cv2.line(image, (x, header - 40), (x, grid.ys[-1]), (30, 30, 30), 3)
    for y in (header - 40, *grid.ys):
        cv2.line(image, (grid.xs[0], y), (grid.xs[-1], y), (30, 30, 30), 3)
    # Month labels in the strip, handwriting in a cell: neither may count as a grid line.
    cv2.putText(
        image, "DEC", (w - strip + 10, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (200, 90, 20), 4
    )
    cv2.putText(
        image, "Dentist 3pm", (30, header + 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (40, 40, 200), 3
    )
    return image, grid


@pytest.mark.parametrize("seed", [0, 6, 20, 24, 25, 31, 47, 60, 77, 99])
def test_flat_synthetic_boards(seed: int) -> None:
    design = design_board(seed)
    image = _bgr(render_board(design))
    found = find_grid_lines(image, design.rows, 7)
    assert found is not None
    assert _error(found, _expected(design.grid, design.rows, 1.0, 1.0)) <= 10


def test_checked_in_synthetic_photos_warped_like_a_read() -> None:
    """Every board in the synthetic eval set, as Claude would get it after the corner warp."""
    boards = sorted(SYNTHETIC.glob("board_*"))
    assert len(boards) >= 40
    for board in boards:
        truth = json.loads((board / "truth.json").read_text())
        design = design_board(truth["seed"])
        iw, ih = truth["image_size"]
        corners = tuple((x / iw, y / ih) for x, y in truth["board_corners"])
        prepared = prepare_image(board / "board.jpg", corners=corners)  # type: ignore[arg-type]
        image = _bgr(Image.open(io.BytesIO(prepared.data)))
        h, w = image.shape[:2]
        sx, sy = w / design.size[0], h / design.size[1]
        found = find_grid_lines(image, design.rows, 7)
        assert found is not None, board.name
        x0, y0, x1, y1 = design.grid
        cell = min((x1 - x0) / 7 * sx, (y1 - y0) / design.rows * sy)
        error = _error(found, _expected(design.grid, design.rows, sx, sy))
        assert error <= 0.15 * cell, (board.name, error, cell)


def test_header_and_label_strip_are_not_mistaken_for_cells() -> None:
    image, grid = ruled_board(rows=4)
    found = find_grid_lines(image, 4, 7)
    assert found is not None
    assert _error(found, grid) <= 3


def test_blank_or_unruled_photo_finds_nothing() -> None:
    assert find_grid_lines(np.full((500, 800, 3), 230, dtype=np.uint8), 5, 7) is None
    noisy = np.random.default_rng(1).integers(0, 255, (500, 800, 3), dtype=np.uint8)
    assert find_grid_lines(noisy, 5, 7) is None


def test_even_grid_and_cells() -> None:
    grid = GridLines.even(10, 20, 700, 400, 4, 7)
    assert (grid.rows, grid.columns) == (4, 7)
    assert grid.box == (10, 20, 700, 400)
    assert grid.cell(1, 1) == (10, 20, 110, 120)
    assert grid.cell(4, 7) == (610, 320, 710, 420)


def test_overlay_draws_on_found_lines_not_an_even_grid() -> None:
    from tests.extract_helpers import RULES
    from wbcal.rules import ReadContext, render_reading

    reading = good_reading()
    image, grid = ruled_board(rows=reading.layout.rows)
    rendered = render_reading(reading, RULES, ReadContext("", ""))
    on_lines = draw_reading(image, reading, rendered, lines=grid)
    even = draw_reading(image, reading, rendered)
    assert not np.array_equal(on_lines, even)
    # Lines that don't match the reading's grid are ignored (even cells instead).
    wrong = GridLines.even(0, 0, 100, 100, 3, 7)
    assert np.array_equal(draw_reading(image, reading, rendered, lines=wrong), even)


def test_overlay_cli_reports_the_found_grid(tmp_path: Path) -> None:
    reading = good_reading()
    image, _ = ruled_board(rows=reading.layout.rows)
    photo = tmp_path / "board.png"
    cv2.imwrite(str(photo), image)
    path = tmp_path / "reading.json"
    path.write_text(reading.model_dump_json())
    env = tmp_path / ".env"
    env.write_text("WBCAL_TIMEZONE=UTC\n")
    out = tmp_path / "o.png"
    args = ["overlay", str(photo), str(path), "--out", str(out), "--env-file", str(env)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "ruled lines" in result.output
    assert out.is_file()
    # --grid still wins: equal cells where it says.
    result = runner.invoke(app, [*args, "--grid", "0,0,900,560"])
    assert result.exit_code == 0, result.output
    assert "equal cells in --grid" in result.output
