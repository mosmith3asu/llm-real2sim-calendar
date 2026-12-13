from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from wbcal.cli import app

runner = CliRunner()
REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "tests" / "data" / "real" / "sample_board_2026-11.jpg"
SYNTH_PHOTO = REPO / "tests" / "data" / "synthetic" / "board_000" / "board.jpg"

SHORT_SCENE = """\
name: short
board_seed: 3
duration: 45
fps: 1
events:
  - {at: 12, write: {seconds: 4, edit: {add: text, text: "Book club"}}}
"""


@pytest.fixture
def scene_file(tmp_path: Path) -> Path:
    path = tmp_path / "short.yaml"
    path.write_text(SHORT_SCENE)
    return path


def test_synth_writes_boards(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["synth", "--out", str(tmp_path / "set"), "--count", "2", "--size", "320x240"]
    )
    assert result.exit_code == 0, result.output
    assert "Wrote 2 boards" in result.output
    truth = json.loads((tmp_path / "set" / "board_000" / "truth.json").read_text())
    assert truth["image_size"] == [320, 240]
    assert (tmp_path / "set" / "board_001" / "board.jpg").is_file()


def test_synth_rejects_bad_size(tmp_path: Path) -> None:
    result = runner.invoke(app, ["synth", "--out", str(tmp_path), "--size", "big"])
    assert result.exit_code != 0


def test_calibrate_finds_synthetic_board(tmp_path: Path) -> None:
    preview = tmp_path / "preview.jpg"
    result = runner.invoke(app, ["calibrate", str(SYNTH_PHOTO), "--out", str(preview)])
    assert result.exit_code == 0, result.output
    assert "WBCAL_BOARD_CROP=" in result.output
    assert preview.is_file()


def test_calibrate_sample_photo_falls_back(tmp_path: Path) -> None:
    result = runner.invoke(app, ["calibrate", str(SAMPLE)])
    assert result.exit_code == 0, result.output
    assert "No board found" in result.output
    assert "wbcal board select" in result.output


def test_calibrate_manual_crop(tmp_path: Path) -> None:
    result = runner.invoke(app, ["calibrate", str(SYNTH_PHOTO), "--crop", "10,20,300,200"])
    assert result.exit_code == 0, result.output
    assert "WBCAL_BOARD_CROP=10,20,300,200" in result.output
    bad = runner.invoke(app, ["calibrate", str(SYNTH_PHOTO), "--crop", "1,2"])
    assert bad.exit_code != 0


def test_calibrate_missing_file(tmp_path: Path) -> None:
    result = runner.invoke(app, ["calibrate", str(tmp_path / "none.jpg")])
    assert result.exit_code == 1


def test_detect_prints_each_frame_and_writes_debug_video(scene_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "debug.avi"
    result = runner.invoke(
        app, ["detect", "--source", str(scene_file), "--sensitivity", "high", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    lines = [line for line in result.output.splitlines() if "t=" in line]
    assert len(lines) == 46
    assert sum(line.startswith("READ") for line in lines) == 2
    assert "2 board read(s)" in result.output
    assert out.stat().st_size > 0


def test_detect_changes_only(scene_file: Path) -> None:
    result = runner.invoke(app, ["detect", "--source", str(scene_file), "--changes-only"])
    assert result.exit_code == 0, result.output
    assert len([line for line in result.output.splitlines() if "t=" in line]) < 20


def test_detect_missing_source(tmp_path: Path) -> None:
    result = runner.invoke(app, ["detect", "--source", str(tmp_path / "gone.mp4")])
    assert result.exit_code == 1
    assert "not found" in result.output


def test_tune_reports_presets(scene_file: Path) -> None:
    result = runner.invoke(app, ["tune", "--source", str(scene_file)])
    assert result.exit_code == 0, result.output
    for name in ("low", "medium", "high"):
        assert name in result.output
    assert "1/1" in result.output


def test_tune_with_explicit_edits(scene_file: Path) -> None:
    result = runner.invoke(app, ["tune", "--source", str(scene_file), "--edits", "14"])
    assert result.exit_code == 0, result.output
    bad = runner.invoke(app, ["tune", "--source", str(scene_file), "--edits", "soon"])
    assert bad.exit_code != 0


def test_tune_on_photos_without_edits(tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(SYNTH_PHOTO.read_bytes())
    result = runner.invoke(app, ["tune", "--source", str(folder)])
    assert result.exit_code == 0, result.output
    assert "misses can't be counted" in result.output


def test_tune_missing_source(tmp_path: Path) -> None:
    result = runner.invoke(app, ["tune", "--source", str(tmp_path / "gone.mp4")])
    assert result.exit_code == 1


def test_scene_renders_video(scene_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "scene.avi"
    result = runner.invoke(app, ["scene", str(scene_file), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "Edits at: 16s" in result.output
    assert out.stat().st_size > 0
