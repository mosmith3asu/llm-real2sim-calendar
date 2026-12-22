"""``wbcal demo`` orchestration against a fake command runner (no camera, Claude or Google)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.extract_helpers import (
    CONFIG,
    RULES,
    TODAY,
    good_reading,
    mostly_uncertain,
    tiny_image,
)
from tests.unit.test_escalation_strategies import region_answer, responder
from wbcal.config import load_settings
from wbcal.demo import Demo, DemoOptions
from wbcal.demo.runner import compare_trace, request_summary
from wbcal.extract import ClaudeExtractor, TierMode
from wbcal.extract.fakes import ScriptedTransport
from wbcal.extract.trace import load_trace

REPO = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)


class Answers:
    """Takes every default, like ``--yes``; records what was asked."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def confirm(self, question: str, default: bool) -> bool:
        self.asked.append(question)
        return default

    def pause(self, message: str) -> None:
        self.asked.append(message)

    def say(self, message: str) -> None:
        pass


def _option(args: Sequence[str], name: str) -> str:
    return args[list(args).index(name) + 1]


class FakeWbcal:
    """Plays the ``wbcal`` commands: makes the files each one would make."""

    def __init__(self, state: Path) -> None:
        self.state = state
        self.calls: list[list[str]] = []
        self.calendar = ["2026-11-03 (all day)  Book club"]

    def _trace(self, folder: Path, escalate: bool, mode: str = "tiered") -> None:
        fast = mostly_uncertain(good_reading()) if escalate else good_reading()
        transport = ScriptedTransport(responder(region_answer("Dentist", "Camping"), fast=fast))
        image = tiny_image(seed=len(self.calls))
        at = NOW + dt.timedelta(seconds=len(self.calls))
        ClaudeExtractor(
            transport, CONFIG, RULES, clock=lambda: at, trace_dir=folder, mode=TierMode(mode)
        ).extract(image, TODAY)
        images = self.state / "images"
        images.mkdir(parents=True, exist_ok=True)
        (images / f"{image.sha256}.jpg").write_bytes(image.data)

    def __call__(self, args: Sequence[str], log: Path | None) -> int:
        args = list(args)
        self.calls.append(args)
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("$ " + " ".join(args) + "\n")
        if args[0] == "systemctl":
            return 3  # inactive
        command = args[2]
        if command == "capture":
            target = Path(args[3])
            if "--seconds" in args:
                target.mkdir(parents=True, exist_ok=True)
                (target / "000000.jpg").write_bytes(tiny_image().data)
            else:
                target.write_bytes(tiny_image().data)
        elif command in {"calibrate", "overlay", "plot-cost", "board"}:
            Path(_option(args, "--out")).write_bytes(b"png")
        elif command == "detect":
            for name in ("--out", "--csv", "--plot"):
                Path(_option(args, name)).write_bytes(b"x")
        elif command == "run" and "--dry-run" not in args:
            source = _option(args, "--source") if "--source" in args else ""
            self._trace(self.state / "readings", escalate=source.endswith("04-messy"))
            self.calendar.append(f"2026-11-1{len(self.calendar)} (all day)  New {len(self.calls)}")
        elif command == "extract":
            forced = "--escalate-above" in args and _option(args, "--escalate-above") == "0"
            self._trace(Path(_option(args, "--save")), forced, _option(args, "--mode"))
        return 0

    def snapshot(self, _settings: object, path: Path) -> list[str]:
        path.write_text("\n".join(self.calendar) + "\n")
        return list(self.calendar)


@pytest.fixture
def env(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text(
        f"WBCAL_TIMEZONE=UTC\nWBCAL_STATE_DIR={tmp_path / 'state'}\n"
        "WBCAL_MIN_SECONDS_BETWEEN_CALLS=120\n"
    )
    return path


def _demo(tmp_path: Path, env: Path, **kw: object) -> tuple[Demo, FakeWbcal, Answers]:
    fake = FakeWbcal(tmp_path / "state")
    answers = Answers()
    options = DemoOptions(out=tmp_path / "out", env_file=env, repo=REPO, seconds=5, **kw)  # type: ignore[arg-type]
    demo = Demo(options, answers, runner=fake, wbcal=("py", "-m"), calendar_snapshot=fake.snapshot)
    return demo, fake, answers


def test_full_run_files_every_segment(tmp_path: Path, env: Path) -> None:
    demo, fake, answers = _demo(tmp_path, env)
    index = demo.run()
    out = tmp_path / "out"
    text = index.read_text()
    for name in ("01-architecture", "02-board-finding", "03-change-detection", "04-extraction",
                 "05-escalation", "06-diff-sync", "07-guards-evals"):  # fmt: skip
        assert f"## {name}" in text, name
    assert "## Problems" not in text
    # The demo settings copy keeps the user's values and adds the overrides.
    demo_env = tmp_path / ".env.demo"
    settings = load_settings(demo_env)
    assert settings.min_seconds_between_calls == 0
    assert settings.save_readings
    assert settings.timezone == "UTC"
    # Replays use the camera's frame interval and stop after the take's reads.
    runs = [c for c in fake.calls if c[2:3] == ["run"] and "--source" in c]
    assert runs and all(_option(c, "--interval") == "0.5" for c in runs)
    assert all(_option(c, "--env-file") == str(demo_env) for c in runs)
    assert any("--dry-run" in c for c in runs)
    # The wipe take deletes most of the calendar, so it is off unless asked for.
    assert not (out / "takes" / "06-wipe").exists()
    assert any("06-wipe" in q for q in answers.asked)
    # Segment 4: the photo, the request and the reading, drawn as an overlay.
    traces = list((out / "04-extraction" / "01-add").glob("*/request.txt"))
    assert traces
    folder = traces[0].parent
    for name in ("sent_to_claude.jpg", "reading.json", "trace.json", "overlay.png"):
        assert (folder / name).is_file(), name
    assert "Today is 2026-11-05" in traces[0].read_text()
    # Segment 5: the messy take escalated, so both tiers are side by side with both overlays.
    messy = out / "05-escalation" / "04-messy"
    side = messy / "tiers_side_by_side.txt"
    assert "STRONG" in side.read_text()
    assert list(messy.glob("*/overlay_fast.png"))
    # Then the same photo once per strategy, forced to escalate, with overlays and a cost chart.
    extracts = [c for c in fake.calls if c[2:3] == ["extract"]]
    assert [_option(c, "--mode") for c in extracts] == [
        "tiered-model",
        "tiered-effort",
        "tiered-region",
    ]
    assert all(_option(c, "--escalate-above") == "0" and "--show-tiers" in c for c in extracts)
    # The photo is the image the take already sent, so corners and filters aren't applied again.
    assert all("--as-read" in c for c in extracts)
    for name in ("overlay_model.png", "overlay_effort.png", "overlay_region.png",
                 "overlay_region_cells.png", "cost_by_strategy.png"):  # fmt: skip
        assert (messy / name).is_file(), name
    regions = [c for c in fake.calls if c[2:3] == ["overlay"] and "--region" in c]
    assert len(regions) == 1 and "region_trace" in regions[0][4]
    (chart,) = [c for c in fake.calls if c[2:3] == ["plot-cost"]]
    assert len([a for a in chart if a.endswith(".json")]) == 3
    assert "cost_by_strategy.png" in text
    # Segment 6: before, after and the difference.
    diff = (out / "06-diff-sync" / "01-add" / "calendar_diff.txt").read_text()
    assert diff.startswith("+ ")
    assert "$" in text and "Claude spend" in text


def test_offline_detection_only(tmp_path: Path, env: Path) -> None:
    demo, fake, _ = _demo(tmp_path, env, offline=True, segments=frozenset({3}))
    demo.run()
    commands = {c[2] for c in fake.calls if c[0] == "py"}
    assert commands == {"capture", "detect", "tune"}
    takes = sorted(p.name for p in (tmp_path / "out" / "03-change-detection").iterdir())
    assert takes == ["01-add", "02-change", "03-erase", "04-messy", "05-occlude"]


def test_reused_takes_are_not_recorded_again(tmp_path: Path, env: Path) -> None:
    takes = tmp_path / "old"
    (takes / "01-add").mkdir(parents=True)
    (takes / "01-add" / "000000.jpg").write_bytes(tiny_image().data)
    demo, fake, _ = _demo(tmp_path, env, offline=True, segments=frozenset({3}), takes_dir=takes)
    demo.run()
    assert not [c for c in fake.calls if c[0] == "py" and c[2] == "capture"]
    assert (tmp_path / "out" / "03-change-detection" / "01-add").is_dir()
    assert not (tmp_path / "out" / "03-change-detection" / "02-change").exists()


def test_failed_steps_are_listed_in_the_index(tmp_path: Path, env: Path) -> None:
    demo, fake, _ = _demo(tmp_path, env, offline=True, segments=frozenset({2}))

    def failing(args: Sequence[str], log: Path | None) -> int:
        fake(args, log)
        return 2 if "calibrate" in args else 0

    demo.runner = failing
    text = demo.run().read_text()
    assert "## Problems" in text
    assert "calibrate" in text


@pytest.mark.parametrize(
    "line",
    ["WBCAL_BOARD_CORNERS=0.1,0.1,0.9,0.1,0.9,0.9,0.1,0.9", "WBCAL_BOARD_CROP=10,20,300,200"],
)
def test_board_preview_uses_the_manual_region(tmp_path: Path, env: Path, line: str) -> None:
    env.write_text(env.read_text() + line + "\n")
    demo, fake, _ = _demo(tmp_path, env, offline=True, segments=frozenset({2}))
    demo.run()
    commands = [c[2:] for c in fake.calls if c[0] == "py"]
    assert not [c for c in commands if c[0] == "calibrate"]
    show = next(c for c in commands if c[:2] == ["board", "show"])
    assert "--env-file" in show
    assert (tmp_path / "out" / "02-board-finding" / "board_outline.jpg").is_file()


def test_board_preview_auto_finds_without_a_manual_region(tmp_path: Path, env: Path) -> None:
    demo, fake, _ = _demo(tmp_path, env, offline=True, segments=frozenset({2}))
    demo.run()
    commands = {c[2] for c in fake.calls if c[0] == "py"}
    assert "calibrate" in commands
    assert "board" not in commands


def test_request_summary_reads_a_trace(tmp_path: Path) -> None:
    FakeWbcal(tmp_path)._trace(tmp_path / "r", escalate=True)
    trace = load_trace(next((tmp_path / "r").glob("*.json")))
    text = request_summary(trace.data)
    assert "claude-haiku-5-5" in text and "claude-opus-5-5" in text
    assert "Escalated: True" in text


@pytest.mark.parametrize(
    ("mode", "label"),
    [
        ("tiered-model", "STRONG, model escalation"),
        ("tiered-effort", "BOOSTED, effort escalation"),
        ("tiered-region", "REGION, region escalation"),
    ],
)
def test_side_by_side_counts_any_escalation_tier(tmp_path: Path, mode: str, label: str) -> None:
    """Effort and region escalations used to show as STRONG ($0.0000)."""
    from wbcal.config import Settings

    FakeWbcal(tmp_path)._trace(tmp_path / "r", escalate=True, mode=mode)
    trace = load_trace(next((tmp_path / "r").glob("*.json")))
    extra = sum(c["cost_usd"] for c in trace.calls if c["tier"] != "fast")
    assert extra > 0
    text = compare_trace(trace.data, Settings(_env_file=None))  # type: ignore[call-arg]
    assert text.splitlines()[0].rstrip().endswith(f"{label} (${extra:.4f})")


def test_cli_demo_architecture_only(
    tmp_path: Path, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from wbcal.cli import app

    monkeypatch.chdir(REPO)
    monkeypatch.setattr("shutil.which", lambda _name: None)  # no systemd service to stop
    out = tmp_path / "material"
    result = CliRunner().invoke(
        app,
        ["demo", "--out", str(out), "--segment", "1", "--offline", "-y", "--env-file", str(env)],
    )
    assert result.exit_code == 0, result.output
    index = (out / "README.md").read_text()
    assert "01-architecture/extraction_diagram_1.mmd" in index
    adrs = (out / "01-architecture" / "adrs.txt").read_text()
    assert adrs.startswith("0001-llm-reads-code-decides.md: ")
    assert "template" not in adrs
    assert (tmp_path / ".env.demo").is_file()


def test_eval_replay_ignores_the_users_settings(tmp_path: Path, env: Path) -> None:
    # Recordings match default settings; the user's .env (models, effort, filters) would
    # change every request, so the replay found no recording and read no board.
    demo, fake, _ = _demo(tmp_path, env, segments=frozenset({7}), offline=True)
    demo.run()
    (replay,) = [c for c in fake.calls if c[2:3] == ["eval"]]
    settings_file = Path(_option(replay, "--env-file"))
    assert settings_file != env
    assert replay.count("--env-file") == 1
    assert "WBCAL_" not in settings_file.read_text()
