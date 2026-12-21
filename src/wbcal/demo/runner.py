"""The guided collection behind ``wbcal demo`` (docs/demo-video.md).

It walks through the board edits of the demo video one at a time. For each edit it records the
Pi camera, replays the frames through the change detector (debug video, CSV, chart), syncs the
calendar from the same frames, and files everything by video segment:

    demo_materials/<stamp>/
      01-architecture/      diagrams, ADR list, tool versions
      02-board-finding/     camera photo, board outline preview
      03-change-detection/  per take: debug video, per-frame CSV and chart, wbcal tune table
      04-extraction/        per take: the photo sent, request summary, reading JSON, overlay
      05-escalation/        fast vs escalated readings, one read per escalation strategy
                            (overlays, region cells and crop, cost chart)
      06-diff-sync/         per take: plan, run summary, calendar before/after and the diff
      07-guards-evals/      held mass delete, status, report, eval replay, simulations
      takes/                the raw camera frames of every take
      README.md             what each file is, by segment, and what the Claude calls cost

Every ``wbcal`` step runs as its own process, exactly as a person would type it, and its output
is saved next to what it made. Steps that call Claude or Google ask first unless ``--yes``.
"""

from __future__ import annotations

import datetime as dt
import json
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from wbcal.config import Settings, load_settings
from wbcal.envfile import set_values
from wbcal.vision.detector import params_from_settings

if TYPE_CHECKING:
    from wbcal.rules import RenderedReading

SEGMENTS = {
    1: "01-architecture",
    2: "02-board-finding",
    3: "03-change-detection",
    4: "04-extraction",
    5: "05-escalation",
    6: "06-diff-sync",
    7: "07-guards-evals",
}
DEMO_OVERRIDES = {
    # A replayed take runs faster than real time; the normal 120 s gap would block its reads.
    "WBCAL_MIN_SECONDS_BETWEEN_CALLS": "0",
    # Keep what was sent to Claude and what came back, for segments 4 and 5.
    "WBCAL_SAVE_READINGS": "true",
}
PACKAGES = (
    "anthropic",
    "langgraph",
    "langchain-mcp-adapters",
    "mcp",
    "pydantic",
    "opencv-python-headless",
    "numpy",
    "google-api-python-client",
    "structlog",
    "typer",
)
STRATEGIES = ("model", "effort", "region")
CALENDAR_DAYS_BEFORE = 45
CALENDAR_DAYS_AFTER = 90


@dataclass(frozen=True)
class Take:
    """One board edit to film."""

    name: str
    instruction: str
    reads: int
    """``--max-reads`` for the sync: the first frame is always read, then the edit."""
    sync: bool = True
    escalation: bool = False
    dry_run: bool = False
    risky: bool = False
    """Deletes most of the calendar until the board is rewritten: asked with default no."""


TAKES: tuple[Take, ...] = (
    Take(
        "01-add",
        "Write one new item on a future day, e.g. 'Dentist 3:30'. Step out of view when done.",
        reads=2,
        dry_run=True,
    ),
    Take("02-change", "Change the time of one existing item, e.g. '7' to '6:30'.", reads=2),
    Take("03-erase", "Erase one item completely.", reads=2),
    Take(
        "04-messy",
        "Write two or three items quickly in deliberately messy handwriting.",
        reads=2,
        escalation=True,
    ),
    Take(
        "05-occlude",
        "Stand in front of the board for about 10 seconds, then step away. Don't write anything.",
        reads=1,
        sync=False,
    ),
    Take(
        "06-wipe",
        "Erase most of the board (more than 5 items). The sync holds this until a second reading "
        "agrees, then deletes them from the calendar; rewrite the board afterwards.",
        reads=3,
        risky=True,
    ),
)


class Prompter(Protocol):
    def confirm(self, question: str, default: bool) -> bool: ...
    def pause(self, message: str) -> None: ...
    def say(self, message: str) -> None: ...


class CommandRunner(Protocol):
    def __call__(self, args: Sequence[str], log: Path | None) -> int:
        """Run ``args``, show its output and save it to ``log``; return the exit code."""
        ...


def run_command(args: Sequence[str], log: Path | None) -> int:
    """Run a command, echoing its output and saving it (with the command line) to ``log``."""
    fh = None
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
        fh = log.open("w", encoding="utf-8")
        fh.write("$ " + " ".join(_display(a) for a in args) + "\n")
    try:
        proc = subprocess.Popen(  # noqa: S603 - our own CLI and system tools, no shell
            list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for line in proc.stdout or ():
            sys.stdout.write(line)
            if fh is not None:
                fh.write(line)
        return proc.wait()
    except FileNotFoundError as exc:
        if fh is not None:
            fh.write(f"error: {exc}\n")
        return 127
    finally:
        if fh is not None:
            fh.close()


def _display(arg: str) -> str:
    return arg if re.fullmatch(r"[\w@%+=:,./-]+", arg) else f"'{arg}'"


@dataclass(frozen=True)
class DemoOptions:
    out: Path
    env_file: Path = Path(".env")
    source: str | None = None
    """Camera override for ``wbcal capture`` (default: the configured camera)."""
    seconds: float = 90.0
    takes_dir: Path | None = None
    """Reuse takes recorded earlier (``<dir>/<take name>/``) instead of the camera."""
    offline: bool = False
    """Skip every step that calls Claude or Google."""
    segments: frozenset[int] = frozenset(SEGMENTS)
    grid: str | None = None
    """``x,y,w,h`` of the grid inside the photo Claude read, for the overlays."""
    repo: Path = Path()
    """The repository checkout (for the diagrams, ADRs, eval report and simulations)."""


@dataclass
class Entry:
    segment: int
    path: Path
    what: str


@dataclass
class Demo:
    """One collection run. Call :meth:`run`."""

    options: DemoOptions
    prompt: Prompter
    runner: CommandRunner = run_command
    wbcal: Sequence[str] = field(default_factory=lambda: (sys.executable, "-m", "wbcal"))
    calendar_snapshot: Callable[[Settings, Path], list[str]] | None = None
    entries: list[Entry] = field(default_factory=list)
    traces: list[Path] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ helpers

    @property
    def out(self) -> Path:
        return self.options.out

    def folder(self, segment: int, *parts: str) -> Path:
        path = self.out.joinpath(SEGMENTS[segment], *parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def note(self, segment: int, path: Path, what: str) -> None:
        if path.exists():
            self.entries.append(Entry(segment, path, what))

    def wb(
        self, args: Sequence[str], log: Path | None, *, demo_env: bool = False, env: bool = True
    ) -> bool:
        """Run ``wbcal <args>``; returns True on success and records a failure otherwise.

        ``env=False`` for the few commands that read no settings (``calibrate``, ``plot-cost``).
        """
        settings_file = self.demo_env if demo_env else self.options.env_file
        extra = ["--env-file", str(settings_file)] if env else []
        code = self.runner([*self.wbcal, *args, *extra], log)
        if code != 0:
            self.problems.append(f"`wbcal {' '.join(args)}` exited with {code}")
        return code == 0

    @property
    def demo_env(self) -> Path:
        env = self.options.env_file
        return env.with_name(env.name + ".demo") if env.name == ".env" else env.with_suffix(".demo")

    def wants(self, segment: int) -> bool:
        return segment in self.options.segments

    @property
    def settings(self) -> Settings:
        return load_settings(self.demo_env if self.demo_env.is_file() else self.options.env_file)

    # ------------------------------------------------------------------ run

    def run(self) -> Path:
        """Collect everything; returns the path of the README index."""
        self.out.mkdir(parents=True, exist_ok=True)
        self.prompt.say(f"Collecting demo material in {self.out}")
        self._write_demo_env()
        with self._service_stopped():
            if self.wants(1):
                self.architecture()
            photo = self.board_finding() if self.wants(2) else None
            if not self.options.offline and photo is not None and self._wants_claude_takes():
                self.baseline(photo)
            for take in TAKES:
                if self._take_needed(take):
                    self.take(take)
            if self.wants(7):
                self.guards_and_evals()
        return self.write_index()

    def _wants_claude_takes(self) -> bool:
        return bool(self.options.segments & {4, 5, 6})

    def _take_needed(self, take: Take) -> bool:
        """A take is filmed if any segment that uses it is wanted."""
        online = not self.options.offline
        uses = {3}
        if take.sync and online:
            uses |= {4, 6}
        if take.escalation and online:
            uses.add(5)
        if take.risky and online:
            uses.add(7)
        return bool(uses & self.options.segments)

    def _write_demo_env(self) -> None:
        if self.demo_env.exists():
            self.demo_env.unlink()
        set_values(self.demo_env, DEMO_OVERRIDES, template=self.options.env_file)
        self.prompt.say(
            f"Wrote {self.demo_env} (a copy of {self.options.env_file} with "
            + ", ".join(f"{k}={v}" for k, v in DEMO_OVERRIDES.items())
            + "). It is git-ignored."
        )

    @contextmanager
    def _service_stopped(self) -> Iterator[None]:
        """Stop the wbcal service while the camera is needed, and start it again after."""
        stopped = False
        if (
            shutil.which("systemctl")
            and self.runner(["systemctl", "is-active", "--quiet", "wbcal"], None) == 0
        ) and self.prompt.confirm(
            "The wbcal service is running and holds the camera. Stop it while recording?",
            True,
        ):
            stopped = self.runner(["sudo", "systemctl", "stop", "wbcal"], None) == 0
        try:
            yield
        finally:
            if stopped and self.prompt.confirm("Start the wbcal service again?", True):
                self.runner(["sudo", "systemctl", "start", "wbcal"], None)

    # ------------------------------------------------------------------ segment 1

    def architecture(self) -> None:
        folder = self.folder(1)
        repo = self.options.repo
        for name in ("README.md", "docs/extraction.md", "docs/implementation-plan.md"):
            source = repo / name
            if not source.is_file():
                continue
            blocks = re.findall(r"```mermaid\n(.*?)```", source.read_text(encoding="utf-8"), re.S)
            for i, block in enumerate(blocks, 1):
                stem = Path(name).stem.lower().replace("-", "_")
                path = folder / f"{stem}_diagram_{i}.mmd"
                path.write_text(block, encoding="utf-8")
                self.note(1, path, f"Mermaid diagram {i} from {name} (render at mermaid.live)")
        adrs = [
            p
            for p in sorted((repo / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md"))
            if not p.name.startswith("0000-")
        ]
        if adrs:
            lines = []
            for adr in adrs:
                first = adr.read_text(encoding="utf-8").splitlines()[:1]
                title = first[0].lstrip("# ").strip() if first else adr.stem
                lines.append(f"{adr.name}: {title}")
            path = folder / "adrs.txt"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.note(1, path, "Architecture decision records, one per line")
        path = folder / "stack.txt"
        lines = [f"python {platform.python_version()} ({platform.system()} {platform.machine()})"]
        for package in PACKAGES:
            try:
                lines.append(f"{package} {metadata.version(package)}")
            except metadata.PackageNotFoundError:
                continue
        with suppress(metadata.PackageNotFoundError):
            lines.insert(0, f"wbcal {metadata.version('wbcal')}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.note(1, path, "Tool and library versions used for the recording")

    # ------------------------------------------------------------------ segment 2

    def board_finding(self) -> Path | None:
        folder = self.folder(2)
        photo = folder / "photo.jpg"
        reused = self.options.takes_dir / "photo.jpg" if self.options.takes_dir else None
        if reused is not None and reused.is_file():
            shutil.copyfile(reused, photo)
        else:
            self.prompt.pause(
                "Segment 2: make sure the whole board is in view and nobody is in front."
            )
            args = ["capture", str(photo)]
            if self.options.source:
                args += ["--source", self.options.source]
            self.wb(args, folder / "capture.txt")
        if not photo.is_file():
            return None
        self.note(2, photo, "Photo from the camera as mounted")
        preview = folder / "board_outline.jpg"
        if self.settings.board_corners is not None or self.settings.board_crop is not None:
            # Hand-picked corners or a fixed crop replace automatic finding everywhere else, so
            # outline what the detector and Claude actually use (`calibrate` only auto-finds).
            log = folder / "board_show.txt"
            self.wb(["board", "show", str(photo), "--out", str(preview)], log)
            self.note(2, preview, "The board region the detector uses (hand-picked), outlined")
            self.note(2, log, "wbcal board show output (which region reads use)")
        else:
            log = folder / "calibrate.txt"
            self.wb(["calibrate", str(photo), "--out", str(preview)], log, env=False)
            self.note(2, preview, "The board region the detector uses, outlined")
            self.note(2, log, "wbcal calibrate output (suggested crop)")
        return photo

    def baseline(self, photo: Path) -> None:
        if not self.prompt.confirm(
            "Sync the calendar to the board as it is now, so each take shows one change? "
            "(one Claude read, writes to the calendar)",
            True,
        ):
            return
        folder = self.folder(6, "00-baseline")
        before = self.snapshot(folder / "calendar_before.txt")
        self.wb(["run", "--once", str(photo)], folder / "run.txt", demo_env=True)
        after = self.snapshot(folder / "calendar_after.txt")
        self.calendar_diff(before, after, folder / "calendar_diff.txt")
        self.note(6, folder / "run.txt", "Baseline sync before the takes")

    # ------------------------------------------------------------------ takes

    def take(self, take: Take) -> None:
        if take.risky and not self.prompt.confirm(
            f"Take {take.name}: {take.instruction} Do this take?", False
        ):
            return
        frames = self.record(take)
        if frames is None:
            return
        self.change_detection(take, frames)
        if not take.sync or self.options.offline:
            return
        if not self.prompt.confirm(
            f"Sync take {take.name} (about {take.reads} Claude reads, writes to the calendar)?",
            True,
        ):
            return
        self.sync(take, frames)

    def record(self, take: Take) -> Path | None:
        frames = self.out / "takes" / take.name
        if self.options.takes_dir is not None:
            source = self.options.takes_dir / take.name
            if source.is_dir():
                if source.resolve() != frames.resolve():
                    shutil.copytree(source, frames, dirs_exist_ok=True)
                return frames
            self.prompt.say(f"No recorded take {source}; skipping {take.name}.")
            return None
        self.prompt.say(f"\n=== Take {take.name} ===\n{take.instruction}")
        wait = self.settle_seconds
        self.prompt.pause(
            f"Start your tripod camera (clap once to sync). Press Enter, step out of view and "
            f"wait {wait:g} s so the detector sees the board still first, then make the edit "
            f"and step away; the Pi records for {self.options.seconds:g} s."
        )
        args = ["capture", str(frames), "--seconds", f"{self.options.seconds:g}"]
        if self.options.source:
            args += ["--source", self.options.source]
        self.wb(args, self.out / "takes" / f"{take.name}.capture.txt")
        if not frames.is_dir() or not any(frames.iterdir()):
            self.problems.append(f"take {take.name} recorded no frames")
            return None
        self.prompt.say("Recording done. Processing...")
        return frames

    @property
    def settle_seconds(self) -> float:
        """How long to wait before editing: the detector needs one still window as reference."""
        return params_from_settings(self.settings).stable_seconds + 5

    @property
    def interval(self) -> float:
        return 1.0 / self.settings.camera_fps

    def change_detection(self, take: Take, frames: Path) -> None:
        if not self.wants(3):
            return
        folder = self.folder(3, take.name)
        interval = f"{self.interval:g}"
        self.wb(
            [
                "detect",
                "--source",
                str(frames),
                "--interval",
                interval,
                "--out",
                str(folder / "detector.mp4"),
                "--panel-height",
                "540",
                "--csv",
                str(folder / "detector.csv"),
                "--plot",
                str(folder / "detector.png"),
                "--changes-only",
            ],
            folder / "detect.txt",
        )
        self.note(3, folder / "detector.mp4", f"{take.name}: frame | board crop | change mask")
        self.note(3, folder / "detector.png", f"{take.name}: changed area vs threshold, reads")
        self.note(3, folder / "detector.csv", f"{take.name}: per-frame detector numbers")
        self.note(3, folder / "detect.txt", f"{take.name}: verdict changes, reads that would fire")
        if take.name == "01-add":
            self.wb(
                ["tune", "--source", str(frames), "--interval", interval],
                folder / "tune.txt",
            )
            self.note(3, folder / "tune.txt", "Calls vs missed edits at each sensitivity preset")

    def sync(self, take: Take, frames: Path) -> None:
        folder = self.folder(6, take.name)
        interval = f"{self.interval:g}"
        replay = ["--source", str(frames), "--interval", interval, "--max-reads", str(take.reads)]
        before = self.snapshot(folder / "calendar_before.txt")
        if take.dry_run:
            self.wb(["run", *replay, "--dry-run"], folder / "plan_dry_run.txt", demo_env=True)
            self.note(6, folder / "plan_dry_run.txt", f"{take.name}: the plan, nothing written")
        known = set(self._trace_files())
        self.wb(["run", *replay], folder / "run.txt", demo_env=True)
        self.note(6, folder / "run.txt", f"{take.name}: run summary per reading")
        after = self.snapshot(folder / "calendar_after.txt")
        self.calendar_diff(before, after, folder / "calendar_diff.txt")
        self.note(6, folder / "calendar_diff.txt", f"{take.name}: owned events added/removed")
        new = [p for p in self._trace_files() if p not in known]
        for trace in new:
            self.collect_trace(take, trace)
        if take.escalation and (self.wants(5)):
            self.escalation(take, new)

    # ------------------------------------------------------------------ segments 4 and 5

    def _trace_files(self) -> list[Path]:
        folder = self.settings.readings_dir
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def collect_trace(self, take: Take, trace: Path, segment: int = 4) -> Path | None:
        from wbcal.extract.trace import load_trace

        try:
            data = load_trace(trace)
        except (ValueError, OSError) as exc:
            self.problems.append(f"could not read {trace}: {exc}")
            return None
        folder = self.folder(segment, take.name, trace.stem)
        shutil.copyfile(trace, folder / "trace.json")
        image = self.settings.images_dir / f"{data.image_sha256}.jpg"
        photo = folder / "sent_to_claude.jpg"
        if image.is_file():
            shutil.copyfile(image, photo)
        (folder / "reading.json").write_text(
            json.dumps(data.data["response"]["reading"], indent=2) + "\n", encoding="utf-8"
        )
        (folder / "request.txt").write_text(request_summary(data.data), encoding="utf-8")
        self.traces.append(trace)
        self.note(segment, photo, f"{take.name}: the image Claude read")
        self.note(segment, folder / "request.txt", f"{take.name}: what was sent, tokens, cost")
        self.note(segment, folder / "reading.json", f"{take.name}: WhiteboardReading returned")
        if photo.is_file():
            self.overlay(photo, trace, folder / "overlay.png", segment, take.name)
            if data.fast_reading is not None:
                self.overlay(
                    photo, trace, folder / "overlay_fast.png", segment, take.name, fast=True
                )
        return folder

    def overlay(
        self,
        photo: Path,
        reading: Path,
        out: Path,
        segment: int,
        label: str,
        *,
        fast: bool = False,
        region: bool = False,
    ) -> None:
        args = ["overlay", str(photo), str(reading), "--out", str(out)]
        if self.options.grid:
            args += ["--grid", self.options.grid]
        if fast:
            args.append("--fast")
        if region:
            args.append("--region")
        self.wb(args, None)
        tier = "fast tier" if fast else "re-read cells and the crop sent" if region else "final"
        self.note(segment, out, f"{label}: {tier} reading drawn on the photo")

    def escalation(self, take: Take, traces: Sequence[Path]) -> None:
        from wbcal.extract.trace import load_trace

        folder = self.folder(5, take.name)
        escalated = [t for t in traces if load_trace(t).fast_reading is not None]
        if escalated:
            trace = escalated[-1]
            self.collect_trace(take, trace, segment=5)
            text = compare_trace(load_trace(trace).data, self.settings)
            path = folder / "tiers_side_by_side.txt"
            path.write_text(text + "\n", encoding="utf-8")
            self.note(5, path, "Fast vs escalated reading of the same photo, with costs")
        else:
            self.prompt.say(
                "This take did not escalate on its own (the common case: about 8% of boards)."
            )
        photo = next(
            (
                self.settings.images_dir / f"{load_trace(t).image_sha256}.jpg"
                for t in reversed(traces)
            ),
            None,
        )
        if photo is None or not photo.is_file():
            return
        if not self.prompt.confirm(
            "Read the same photo once per escalation strategy (model, effort, region), "
            "escalating if anything is tagged? (three Haiku reads plus the re-reads, "
            "about $0.10)",
            True,
        ):
            return
        self.compare_strategies(photo, folder)

    def compare_strategies(self, photo: Path, folder: Path) -> None:
        """Segment 5: one photo, each escalation strategy forced, with overlays and a cost chart."""
        from wbcal.extract.trace import load_trace

        saved: list[Path] = []
        for strategy in STRATEGIES:
            mode = f"tiered-{strategy}"
            save = folder / f"{strategy}_trace"
            log = folder / f"extract_{strategy}.txt"
            # The photo is the board image the take's sync already sent (cropped, filtered):
            # --as-read stops the hand-picked corners and filters being applied a second time.
            args = ["extract", str(photo), "--mode", mode, "--escalate-above", "0", "--as-read"]
            self.wb([*args, "--show-tiers", "--save", str(save)], log, demo_env=True)
            self.note(5, log, f"{strategy} escalation: fast and escalated readings side by side")
            found = sorted(save.glob("*.json")) if save.is_dir() else []
            if not found:
                continue
            trace = found[-1]
            saved.append(trace)
            data = load_trace(trace)
            self.overlay(photo, trace, folder / f"overlay_{strategy}.png", 5, strategy)
            if data.region_cells:
                self.overlay(
                    photo, trace, folder / "overlay_region_cells.png", 5, strategy, region=True
                )
        if saved:
            chart = folder / "cost_by_strategy.png"
            self.wb(["plot-cost", *map(str, saved), "--out", str(chart)], None, env=False)
            self.note(5, chart, "What each strategy's reading cost, split by kind of token")

    # ------------------------------------------------------------------ segment 7

    def guards_and_evals(self) -> None:
        folder = self.folder(7)
        wipe = self.out / SEGMENTS[6] / "06-wipe" / "run.txt"
        if wipe.is_file():
            path = folder / "mass_delete_run.txt"
            shutil.copyfile(wipe, path)
            self.note(7, path, "Wipe take: the plan is held, then confirmed by the next reading")
        if not self.options.offline:
            self.wb(["status"], folder / "status.txt")
            self.note(7, folder / "status.txt", "wbcal status: state, spend vs budget, readings")
            self.wb(["report", "--days", "1", "--readings"], folder / "report.txt")
            self.note(7, folder / "report.txt", "wbcal report: today's readings and cost")
        repo = self.options.repo
        reports = sorted((repo / "docs" / "evals").glob("*-tiers-*.md"))
        if reports:
            path = folder / reports[-1].name
            shutil.copyfile(reports[-1], path)
            self.note(7, path, "Latest eval report (accuracy, escalation rate, cost per board)")
        sims = repo / "tests" / "data" / "simulations"
        if sims.is_dir():
            self.wb(["simulate", str(sims)], folder / "simulate.txt")
            self.note(7, folder / "simulate.txt", "Offline end-to-end scenarios (free)")
        if (repo / "tests" / "data" / "recorded").is_dir() and self.prompt.confirm(
            "Replay the recorded eval set (free, takes a minute or two)?", True
        ):
            # The recordings were made with default settings; this Pi's .env (models, effort,
            # threshold, filters) would change every request, so no recording would match.
            defaults = folder / "eval_defaults.env"
            defaults.write_text("# Empty on purpose: the eval replay uses default settings.\n")
            self.wb(
                ["eval", "--mode", "tiered", "--env-file", str(defaults)],
                folder / "eval_replay.txt",
                env=False,
            )
            self.note(7, folder / "eval_replay.txt", "Eval replay from recorded responses (free)")

    # ------------------------------------------------------------------ calendar

    def snapshot(self, path: Path) -> list[str]:
        if self.options.offline:
            return []
        take = self.calendar_snapshot or snapshot_calendar
        try:
            lines = take(self.settings, path)
        except Exception as exc:
            self.problems.append(f"calendar snapshot failed: {exc}")
            return []
        self.note(6, path, "Owned events in the calendar at this point")
        return lines

    def calendar_diff(self, before: list[str], after: list[str], path: Path) -> None:
        if self.options.offline:
            return
        gone = [f"- {line}" for line in before if line not in after]
        new = [f"+ {line}" for line in after if line not in before]
        path.write_text("\n".join(gone + new or ["(no change)"]) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ index

    def write_index(self) -> Path:
        cost = 0.0
        for trace in self.traces:
            try:
                cost += float(json.loads(trace.read_text("utf-8"))["response"]["cost_usd"])
            except (OSError, ValueError, KeyError):
                continue
        lines = [
            "# Demo video material",
            "",
            f"Collected {dt.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} by `wbcal demo`.",
            f"Claude spend in the collected readings: ${cost:.4f}.",
            "",
        ]
        for segment, name in SEGMENTS.items():
            items = [e for e in self.entries if e.segment == segment]
            if not items:
                continue
            lines += [f"## {name}", ""]
            seen: set[Path] = set()
            for entry in items:
                if entry.path in seen:
                    continue
                seen.add(entry.path)
                rel = entry.path.relative_to(self.out).as_posix()
                lines.append(f"- [{rel}]({rel}): {entry.what}")
            lines.append("")
        if self.problems:
            lines += ["## Problems", ""] + [f"- {p}" for p in self.problems] + [""]
        path = self.out / "README.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        self.prompt.say(f"\nIndex written to {path}")
        if self.problems:
            self.prompt.say(f"{len(self.problems)} step(s) had problems; see the index.")
        return path


# ---------------------------------------------------------------------- text helpers


def request_summary(trace: Mapping[str, Any]) -> str:
    """A readable account of one trace: what was sent, each call, what it cost."""
    req, res = trace["request"], trace["response"]
    lines = [
        f"Prompt: {req['prompt_version']} (digest {req['prompt_digest']}), {req['prompt_file']}",
        f"Cached prefix: {req['cached_prefix']}",
        f"Output: {req['output_config']} v{req['schema_version']} ({req['schema_digest']})",
        f"max_tokens: {req['max_tokens']}",
        "After the cache breakpoint:",
    ]
    for part in req["after_cache"]:
        if part["type"] == "text":
            lines.append(f"  text:  {part['text']}")
        else:
            lines.append(f"  image: {part['media_type']} sha256 {part['sha256'][:12]}")
    lines += ["", "Calls:"]
    for call in res["calls"]:
        lines.append(
            f"  {call['tier']:<6} {call['model']} effort={call['effort']} "
            f"stop={call['stop_reason']} in={call['input_tokens']} out={call['output_tokens']} "
            f"cache_read={call['cache_read_tokens']} ${call['cost_usd']:.4f} "
            f"{call['latency_s']}s alignment_ok={call['alignment_ok']}"
            + (" (re-ask with alignment feedback)" if call["with_alignment_feedback"] else "")
        )
    rendered = res["rendered"]
    lines += [
        "",
        f"Used: {res['tier']} tier, {res['model']}; total ${res['cost_usd']:.4f}",
        f"Escalated: {res['escalated']}"
        + (f" ({'; '.join(res['escalation_reasons'])})" if res["escalation_reasons"] else ""),
        f"Events: {len(rendered['events'])}, not synced: {len(rendered['skipped'])}, "
        f"tagged: {rendered['tagged_ratio']:.0%}, alignment ok: {rendered['alignment_ok']}",
    ]
    return "\n".join(lines) + "\n"


def _render(raw: Mapping[str, Any], settings: Settings) -> RenderedReading:
    from wbcal.contract import WhiteboardReading
    from wbcal.rules import ReadContext, RuleConfig, render_reading

    return render_reading(
        WhiteboardReading.model_validate(raw),
        RuleConfig.from_settings(settings),
        ReadContext("", ""),
    )


def compare_trace(trace: Mapping[str, Any], settings: Settings) -> str:
    """Side by side of an escalated trace's fast and final readings."""
    from wbcal.extract.compare import side_by_side

    res = trace["response"]
    calls = res["calls"]
    return side_by_side(
        _render(res["fast_reading"], settings),
        _render(res["reading"], settings),
        fast_cost=sum(c["cost_usd"] for c in calls if c["tier"] == "fast"),
        strong_cost=sum(c["cost_usd"] for c in calls if c["tier"] != "fast"),
        reasons=res["escalation_reasons"],
        strong_label=_escalated_label(res),
    )


def _escalated_label(response: Mapping[str, Any]) -> str:
    """Column title for the escalated reading: its tier, and the strategy when traced."""
    tier = str(response.get("tier") or "strong").upper()
    strategy = response.get("escalation_strategy")
    return f"{tier}, {strategy} escalation" if strategy else tier


def snapshot_calendar(settings: Settings, path: Path) -> list[str]:
    """Write the app's own events around today to ``path`` (text and ``.json``); return lines."""
    from wbcal.calendar.factory import close_backend, open_backend
    from wbcal.live.dryrun import describe_when

    today = dt.datetime.now(settings.tz).date()
    backend = open_backend(settings)
    try:
        events = backend.list_events(
            today - dt.timedelta(days=CALENDAR_DAYS_BEFORE),
            today + dt.timedelta(days=CALENDAR_DAYS_AFTER),
        )
    finally:
        close_backend(backend)
    owned = sorted(
        (e for e in events if e.owned), key=lambda e: (str(e.fields.start), e.fields.title)
    )
    lines = [f"{describe_when(e.fields)}  {e.fields.title}" for e in owned]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines or ["(no events)"]) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(
        json.dumps(
            [
                {
                    "title": e.fields.title,
                    "start": str(e.fields.start),
                    "end": str(e.fields.end),
                    "all_day": e.fields.all_day,
                    "description": e.fields.description,
                }
                for e in owned
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return lines
