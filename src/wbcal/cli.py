"""The ``wbcal`` command-line interface."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from wbcal import __version__
from wbcal.config import Sensitivity, Settings, load_settings
from wbcal.doctor import Status, run_checks, worst

if TYPE_CHECKING:
    from anthropic import Anthropic

    from wbcal.budget import BudgetLedger
    from wbcal.evals.cases import EvalCase
    from wbcal.evals.runner import EvalRun
    from wbcal.extract import ExtractorConfig, TierMode
    from wbcal.extract.transport import FixtureStore
    from wbcal.vision.filters import ImageFilters

app = typer.Typer(
    name="wbcal",
    help="Keep Google Calendar in sync with a hand-drawn whiteboard calendar.",
    no_args_is_help=True,
    add_completion=False,
)

_SYMBOL = {Status.OK: "[ok]  ", Status.WARN: "[warn]", Status.FAIL: "[FAIL]"}


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"wbcal {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Keep Google Calendar in sync with a hand-drawn whiteboard calendar."""


@app.command()
def doctor(
    env_file: Annotated[Path, typer.Option("--env-file", help="Settings file to check.")] = Path(
        ".env"
    ),
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit non-zero on warnings too.")
    ] = False,
    online: Annotated[
        bool,
        typer.Option("--online", help="Also sign in to Google and open the target calendar."),
    ] = False,
) -> None:
    """Check Python, configuration and credentials. Offline unless --online is given."""
    checks = run_checks(env_file, online=online)
    for check in checks:
        typer.echo(f"{_SYMBOL[check.status]} {check.name}: {check.detail}")
        if check.hint and check.status is not Status.OK:
            typer.echo(f"         -> {check.hint}")
    overall = worst(checks)
    summary = {
        Status.OK: "All checks passed.",
        Status.WARN: "Ready for offline work; fix the warnings before a live run.",
        Status.FAIL: "Some checks failed; fix them before running wbcal.",
    }[overall]
    typer.echo(summary)
    if overall is Status.FAIL or (strict and overall is Status.WARN):
        raise typer.Exit(code=1)


# ---------------------------------------------------------------- Phase 2: vision


def _parse_size(text: str) -> tuple[int, int]:
    width, sep, height = text.lower().partition("x")
    if not sep or not width.isdigit() or not height.isdigit():
        msg = f"expected WIDTHxHEIGHT, got {text!r}"
        raise typer.BadParameter(msg)
    return int(width), int(height)


def _parse_crop(text: str | None) -> tuple[int, int, int, int] | None:
    if text is None:
        return None
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        msg = f"expected x,y,w,h, got {text!r}"
        raise typer.BadParameter(msg)
    x, y, w, h = (int(p) for p in parts)
    return (x, y, w, h)


@app.command()
def synth(
    out: Annotated[Path, typer.Option("--out", help="Folder to write board_NNN/ folders into.")],
    count: Annotated[int, typer.Option("--count", min=1, help="Number of boards.")] = 50,
    seed: Annotated[int, typer.Option("--seed", min=0, help="Seed of the first board.")] = 0,
    size: Annotated[str, typer.Option("--size", help="Photo size, WIDTHxHEIGHT.")] = "1280x960",
) -> None:
    """Render seeded synthetic whiteboard photos with their ground truth. Offline and free."""
    from wbcal.synth.dataset import write_dataset

    truths = write_dataset(out, count, seed, _parse_size(size))
    formats: dict[str, int] = {}
    for truth in truths:
        formats[truth.format] = formats.get(truth.format, 0) + 1
    events = sum(len(t.reading.events) for t in truths)
    mix = ", ".join(f"{n} {name}" for name, n in sorted(formats.items()))
    typer.echo(f"Wrote {len(truths)} boards ({mix}) with {events} events to {out}")


@app.command()
def calibrate(
    image: Annotated[Path, typer.Argument(help="A photo from the camera, as it is mounted.")],
    out: Annotated[
        Path | None, typer.Option("--out", help="Write a preview with the board outlined.")
    ] = None,
    crop: Annotated[
        str | None, typer.Option("--crop", help="Check a manual crop x,y,w,h instead.")
    ] = None,
) -> None:
    """Find the board in a photo and suggest WBCAL_BOARD_CROP. No markers needed."""
    import cv2

    from wbcal.vision.board import BoardRegion, draw_region, find_board
    from wbcal.vision.frames import FrameSourceError, read_image

    try:
        frame = read_image(image)
    except FrameSourceError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    manual = _parse_crop(crop)
    region = BoardRegion.from_crop(manual) if manual else find_board(frame)
    height, width = frame.shape[:2]
    if region is None:
        typer.echo(
            "No board found: it may blend into the wall behind it. The whole frame will be used.\n"
            f"To outline it by hand, click its four corners with: wbcal board select {image}"
        )
        region = BoardRegion.full_frame(width, height)
    else:
        x, y, w, h = region.bounding_crop()
        share = w * h / (width * height)
        typer.echo(f"Board {region.source.value}: {share:.0%} of the frame.")
        typer.echo(f"Add this line to .env to pin it: WBCAL_BOARD_CROP={x},{y},{w},{h}")
    if out is not None:
        cv2.imwrite(str(out), draw_region(frame, region))
        typer.echo(f"Preview written to {out}")


SourceOption = Annotated[
    str,
    typer.Option(
        "--source",
        help="Video file, folder of photos, scenario .yaml, webcam[:N|:PATH] or picamera[:N].",
    ),
]


@app.command()
def detect(
    source: SourceOption,
    sensitivity: Annotated[
        Sensitivity | None, typer.Option("--sensitivity", help="Preset; default from settings.")
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write a debug video: frame | board crop | change mask."),
    ] = None,
    changes_only: Annotated[
        bool, typer.Option("--changes-only", help="Print only frames where the verdict changes.")
    ] = False,
    interval: Annotated[
        float, typer.Option("--interval", help="Seconds between photos in a folder.")
    ] = 1.0,
    every_nth: Annotated[
        int, typer.Option("--every-nth", min=1, help="Use every Nth video frame.")
    ] = 1,
    csv_out: Annotated[
        Path | None, typer.Option("--csv", help="Write every frame's numbers to a CSV file.")
    ] = None,
    plot_out: Annotated[
        Path | None,
        typer.Option("--plot", help="Write a chart of changed area, motion and reads (.png)."),
    ] = None,
    panel_height: Annotated[
        int, typer.Option("--panel-height", min=120, help="Height of each debug video panel.")
    ] = 360,
    fps: Annotated[float, typer.Option("--fps", min=0.1, help="Debug video frame rate.")] = 2.0,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Run the change detector on a recording and show its decision for each frame. Offline."""
    from dataclasses import replace

    from wbcal.sources import open_source
    from wbcal.vision.board import resolve_region
    from wbcal.vision.debug import MosaicWriter, mosaic
    from wbcal.vision.detector import ChangeDetector, params_from_settings
    from wbcal.vision.frames import FrameSourceError
    from wbcal.vision.plot import DecisionCsv, Sample, plot_decisions

    settings = load_settings(env_file)
    if sensitivity is not None:
        settings = settings.model_copy(update={"sensitivity": sensitivity})
    params = params_from_settings(settings)
    src = open_source(source, interval=interval, every_nth=every_nth)
    detector: ChangeDetector | None = None
    writer = MosaicWriter(out, fps=fps) if out else None
    table = DecisionCsv(csv_out) if csv_out else None
    samples: list[Sample] = []
    reads = 0
    last_reason = None
    try:
        for frame in src.frames():
            if detector is None:
                region = resolve_region(frame.image, settings.board_crop, settings.board_corners)
                detector = ChangeDetector(params, region)
                typer.echo(f"Board region: {region.source.value}; params: {replace(params)}")
            decision = detector.update(frame)
            reads += decision.fire
            if not changes_only or decision.fire or decision.reason != last_reason:
                typer.echo(("READ  " if decision.fire else "      ") + decision.summary())
            last_reason = decision.reason
            samples.append(Sample.of(decision))
            if table is not None:
                table.write(decision)
            if writer is not None:
                writer.write(mosaic(frame.image, detector.region or region, decision, panel_height))
    except FrameSourceError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        if writer is not None:
            writer.close()
        if table is not None:
            table.close()
    typer.echo(f"{reads} board read(s) would have been sent to Claude.")
    if out is not None:
        typer.echo(f"Debug video written to {out}")
    if csv_out is not None:
        typer.echo(f"Frame numbers written to {csv_out}")
    if plot_out is not None:
        import cv2

        cv2.imwrite(str(plot_out), plot_decisions(samples, params.min_changed_area))
        typer.echo(f"Chart written to {plot_out}")


@app.command()
def tune(
    source: SourceOption,
    edits: Annotated[
        str | None,
        typer.Option(
            "--edits",
            help="Comma-separated times (s) when real edits finished, to count misses. "
            "Scenario files supply their own.",
        ),
    ] = None,
    interval: Annotated[float, typer.Option("--interval")] = 1.0,
    every_nth: Annotated[int, typer.Option("--every-nth", min=1)] = 1,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Replay a recording at every sensitivity preset: calls made vs. edits missed. Offline."""
    from wbcal.sources import open_source
    from wbcal.synth.scene import SyntheticSceneSource
    from wbcal.vision.board import resolve_region
    from wbcal.vision.frames import FrameSourceError
    from wbcal.vision.tune import format_report, preset_table, replay

    settings = load_settings(env_file)
    src = open_source(source, interval=interval, every_nth=every_nth)
    if edits:
        try:
            edit_times = [float(t) for t in edits.split(",")]
        except ValueError as exc:
            msg = f"expected comma-separated seconds, got {edits!r}"
            raise typer.BadParameter(msg) from exc
    elif isinstance(src, SyntheticSceneSource):
        edit_times = [e.applied_at for e in src.edits]
    else:
        edit_times = []
    try:
        results = replay(
            src.frames(),
            preset_table(),
            lambda img: resolve_region(img, settings.board_crop, settings.board_corners),
            edit_times,
        )
    except FrameSourceError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(format_report(results, edit_times))
    if not edit_times:
        typer.echo("No edit times given (--edits), so misses can't be counted.")


@app.command()
def scene(
    scenario: Annotated[Path, typer.Argument(help="Scenario YAML.")],
    out: Annotated[Path, typer.Option("--out", help="Video file to write (.mp4 or .avi).")],
) -> None:
    """Render a synthetic scenario to a video, e.g. to try `wbcal detect` on it."""
    from wbcal.synth.scene import Scenario, SyntheticSceneSource
    from wbcal.vision.debug import MosaicWriter

    sc = Scenario.load(scenario)
    src = SyntheticSceneSource(sc)
    with MosaicWriter(out, fps=sc.fps) as writer:
        for frame in src.frames():
            writer.write(frame.image)
    edits = ", ".join(f"{e.applied_at:.0f}s" for e in src.edits) or "none"
    typer.echo(f"Wrote {out} ({sc.duration:.0f}s at {sc.fps:g} fps). Edits at: {edits}")


# ---------------------------------------------------------------- Phase 3: extraction and evals

DEFAULT_EVAL_DATASETS = (Path("tests/data/real"), Path("tests/data/synthetic"))
DEFAULT_FIXTURES = Path("tests/data/recorded")


def _client(env_file: Path) -> tuple[Settings, Anthropic]:
    """Settings and an SDK client, or a clear error when there are no Claude credentials."""
    from anthropic import Anthropic

    from wbcal.doctor import check_anthropic

    settings = load_settings(env_file)
    check = check_anthropic(settings)
    if check.status is not Status.OK:
        typer.echo(f"error: {check.detail}. {check.hint}", err=True)
        raise typer.Exit(code=2)
    key = settings.anthropic_api_key
    return settings, Anthropic(api_key=key.get_secret_value()) if key else Anthropic()


def _load_image_filters(path: Path) -> ImageFilters:
    from wbcal.vision.filters import FilterFileError, load_filters

    try:
        return load_filters(path)
    except FilterFileError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@app.command()
def extract(
    photo: Annotated[Path, typer.Argument(help="A board photo.", exists=True, dir_okay=False)],
    mode: Annotated[
        str,
        typer.Option(
            "--mode",
            help="tiered (WBCAL_ESCALATION_STRATEGY), fast, strong, tiered-model, "
            "tiered-effort or tiered-region.",
        ),
    ] = "tiered",
    escalate_above: Annotated[
        float | None,
        typer.Option(
            "--escalate-above",
            min=0.0,
            max=1.0,
            help="Escalate when more than this share of events is tagged, for this read only "
            "(default WBCAL_ESCALATE_UNCERTAIN_RATIO). 0 escalates if anything is tagged.",
        ),
    ] = None,
    today: Annotated[
        str | None, typer.Option("--today", help="Date to read the board as of (YYYY-MM-DD).")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the raw reading.")] = False,
    show_tiers: Annotated[
        bool,
        typer.Option("--show-tiers", help="Show the fast and strong readings side by side."),
    ] = False,
    save: Annotated[
        Path | None,
        typer.Option("--save", help="Write a reading trace (request and response) here."),
    ] = None,
    use_filters: Annotated[
        bool,
        typer.Option(
            "--filters/--no-filters",
            help="Apply the tuned image filters (WBCAL_IMAGE_FILTERS_FILE), as the live loop does.",
        ),
    ] = True,
    as_read: Annotated[
        bool,
        typer.Option(
            "--as-read",
            help="The photo is an image Claude already read (data/runtime/images/): send it "
            "as it is, with no board crop and no filters, so they aren't applied twice.",
        ),
    ] = False,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Read one photo with Claude (a live call that costs money) and print the events."""
    import datetime as dt

    from wbcal.budget import BudgetLedger, Limits, Purpose
    from wbcal.extract import ClaudeExtractor, ExtractionError, ExtractorConfig, TierMode
    from wbcal.extract.image import prepare_image
    from wbcal.extract.transport import SDKTransport
    from wbcal.log import bind_run_id, configure_logging
    from wbcal.rules import RuleConfig

    configure_logging()
    settings, client = _client(env_file)
    ledger = BudgetLedger(
        settings.budget_ledger_path, Limits(monthly_budget_usd=settings.monthly_budget_usd)
    )
    config = ExtractorConfig.from_settings(settings)
    if escalate_above is not None:
        from dataclasses import replace

        config = replace(config, escalate_uncertain_ratio=escalate_above)
    extractor = ClaudeExtractor(
        SDKTransport(client),
        config,
        RuleConfig.from_settings(settings),
        ledger=ledger,
        purpose=Purpose.MANUAL,
        mode=TierMode(mode),
        run_id=bind_run_id(),
        trace_dir=save,
    )
    day = dt.date.fromisoformat(today) if today else dt.datetime.now(settings.tz).date()
    filters = (
        _load_image_filters(settings.image_filters_path) if use_filters and not as_read else None
    )
    try:
        if as_read:
            image = prepare_image(photo, find_board=False)
        else:
            image = prepare_image(
                photo, crop=settings.board_crop, corners=settings.board_corners, filters=filters
            )
        if image.filters:
            typer.echo(f"Image filters: {image.filters}", err=as_json)
        result = extractor.extract(image, day)
    except (ExtractionError, RuntimeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if extractor.last_trace is not None:
        typer.echo(f"Trace written to {extractor.last_trace}", err=as_json)
    if as_json:
        typer.echo(result.reading.model_dump_json(indent=2))
        return
    if show_tiers:
        from wbcal.extract.compare import format_tiers

        typer.echo(format_tiers(result))
        return
    typer.echo(
        f"{result.reading.layout.description} ({len(result.reading.anchors)} dates, "
        f"read by {result.model}, ${result.cost_usd:.4f})"
    )
    if result.escalated:
        typer.echo("Escalated: " + "; ".join(result.escalation_reasons))
    for event in sorted(result.rendered.events, key=lambda e: e.start_date):
        typer.echo(f"  {event.start_date}  {event.fields.title}")
    for skipped in result.rendered.skipped:
        typer.echo(f"  skipped: {skipped.title} ({skipped.reason.value})")


@app.command()
def overlay(
    image: Annotated[Path, typer.Argument(help="The board photo Claude read.", exists=True)],
    reading: Annotated[
        Path,
        typer.Argument(
            help="A reading trace, or the output of `wbcal extract --json`.", exists=True
        ),
    ],
    out: Annotated[Path, typer.Option("--out", help="Image to write (.png or .jpg).")],
    grid: Annotated[
        str | None,
        typer.Option(
            "--grid",
            help="Where the grid sits in the photo, x,y,w,h, as equal cells "
            "(default: find the board's ruled lines, else the whole photo).",
        ),
    ] = None,
    fast: Annotated[
        bool, typer.Option("--fast", help="Draw the fast tier's reading from an escalated trace.")
    ] = False,
    region: Annotated[
        bool,
        typer.Option(
            "--region",
            help="Mark the cells a region escalation re-read and show the crop it sent "
            "(needs a trace from a region escalation).",
        ),
    ] = False,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Draw a reading on the photo: grid, resolved dates, events coloured by tag. Offline."""
    import cv2

    from wbcal.alignment import check_alignment
    from wbcal.extract.image import load_photo
    from wbcal.extract.trace import load_reading
    from wbcal.rules import ReadContext, RuleConfig, render_reading
    from wbcal.vision.gridlines import find_grid_lines
    from wbcal.vision.overlay import GridBox, draw_reading

    settings = load_settings(env_file)
    try:
        final, fast_reading = load_reading(reading)
    except (ValueError, KeyError) as exc:
        typer.echo(f"error: {reading} is not a reading: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    chosen, label = final, "final reading"
    if fast:
        if fast_reading is None:
            typer.echo("error: this file has no fast-tier reading (it was not escalated)", err=True)
            raise typer.Exit(code=1)
        chosen, label = fast_reading, "fast tier reading"
    trace = None
    if region:
        from wbcal.extract.trace import load_trace

        try:
            trace = load_trace(reading)
        except ValueError as exc:
            typer.echo(f"error: --region needs a reading trace: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        if not trace.region_cells:
            typer.echo("error: this trace is not from a region escalation", err=True)
            raise typer.Exit(code=1)
        label = "region escalation: fast reading with re-read cells merged"
    rendered = render_reading(
        chosen, RuleConfig.from_settings(settings), ReadContext("", ""), check_alignment(chosen)
    )
    box = _parse_crop(grid)
    photo = load_photo(image)
    rows, cols = chosen.layout.rows, chosen.layout.columns
    lines = None if box else find_grid_lines(photo, rows, cols)
    if box:
        where = f"equal cells in --grid {grid}"
    elif lines is not None:
        where = "on the board's ruled lines (found at --grid {},{},{},{})".format(*lines.box)
    else:
        where = "as equal cells over the whole photo (no ruled lines found; pass --grid x,y,w,h)"
    picture = draw_reading(
        photo,
        chosen,
        rendered,
        grid_box=GridBox(*box) if box else None,
        lines=lines,
        caption=label,
    )
    if trace is not None:
        from wbcal.vision.overlay import draw_region_escalation

        picture = draw_region_escalation(
            picture,
            chosen,
            trace.region_cells,
            trace.region_crop_box,
            source_size=trace.image_size,
            photo_size=(photo.shape[1], photo.shape[0]),
            grid_box=GridBox(*box) if box else None,
            lines=lines,
        )
    if not cv2.imwrite(str(out), picture):
        typer.echo(f"error: could not write {out} (use .png or .jpg)", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"Overlay written to {out}: {len(rendered.events)} events, "
        f"{len(rendered.skipped)} not synced, grid {rows}x{cols} drawn {where}."
    )


@app.command(name="eval")
def eval_(
    dataset: Annotated[
        list[Path] | None,
        typer.Option("--dataset", help="Folder of boards (repeatable). Default: real + synthetic."),
    ] = None,
    mode: Annotated[
        list[str] | None,
        typer.Option(
            "--mode",
            help="fast, strong, tiered, or a forced escalation strategy: tiered-model, "
            "tiered-effort, tiered-region (repeatable). Default: fast, strong and tiered.",
        ),
    ] = None,
    fixtures: Annotated[
        Path, typer.Option("--fixtures", help="Recorded responses folder.")
    ] = DEFAULT_FIXTURES,
    record: Annotated[
        bool,
        typer.Option("--record", help="Call Claude for requests not yet recorded (costs money)."),
    ] = False,
    rerecord: Annotated[
        bool, typer.Option("--rerecord", help="With --record, replace existing recordings.")
    ] = False,
    batch: Annotated[
        bool,
        typer.Option(
            "--batch", help="With --record, send first reads as a Message Batch (half price)."
        ),
    ] = False,
    repeat: Annotated[int, typer.Option("--repeat", min=1, help="Reads per board.")] = 1,
    limit: Annotated[
        int | None, typer.Option("--limit", min=1, help="Only the first N boards.")
    ] = None,
    strong_every: Annotated[
        int,
        typer.Option(
            "--strong-every",
            min=1,
            help="Strong-only mode reads real photos and every Nth synthetic board.",
        ),
    ] = 5,
    max_cost: Annotated[
        float, typer.Option("--max-cost", min=0.0, help="Stop recording past this many dollars.")
    ] = 3.0,
    report_dir: Annotated[
        Path | None, typer.Option("--report-dir", help="Write the Markdown report here.")
    ] = None,
    details: Annotated[
        bool, typer.Option("--details", help="List every mismatch item by item.")
    ] = False,
    require_all: Annotated[
        bool,
        typer.Option("--require-all", help="Exit non-zero if any board could not be read."),
    ] = False,
    filters_file: Annotated[
        Path | None,
        typer.Option(
            "--filters",
            exists=True,
            dir_okay=False,
            help="Apply these image filters (from `wbcal filters tune`) to every board. "
            "Filtered images are new requests: they need --record once.",
        ),
    ] = None,
    plots: Annotated[
        Path | None,
        typer.Option(
            "--plots",
            file_okay=False,
            help="Write charts here: cost vs F1 per mode, and for tiered modes what each "
            "escalation did and what it cost (docs/escalation.md).",
        ),
    ] = None,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Score the extractor on labelled boards. Replays recordings unless --record is given."""
    from wbcal.budget import BudgetLedger, Limits
    from wbcal.evals.cases import load_cases
    from wbcal.evals.report import render_report, write_report
    from wbcal.evals.runner import DEFAULT_MODES, default_strong_subset, run_eval
    from wbcal.extract import ExtractorConfig, TierMode
    from wbcal.extract.transport import (
        FixtureStore,
        RecordingTransport,
        ReplayTransport,
        SDKTransport,
        Transport,
    )
    from wbcal.log import bind_run_id, configure_logging
    from wbcal.rules import RuleConfig

    configure_logging(level="WARNING")
    if (batch or rerecord) and not record:
        typer.echo("error: --batch and --rerecord need --record", err=True)
        raise typer.Exit(code=2)
    modes = [TierMode(m) for m in mode] if mode else list(DEFAULT_MODES)
    settings = load_settings(env_file)
    client: Anthropic | None = None
    if record:
        settings, client = _client(env_file)
    rules = RuleConfig.from_settings(settings)
    config = ExtractorConfig.from_settings(settings)
    roots = list(dataset or DEFAULT_EVAL_DATASETS)
    missing = [str(root) for root in roots if not root.is_dir()]
    if missing:
        typer.echo(f"error: dataset folder not found: {', '.join(missing)}", err=True)
        raise typer.Exit(code=2)
    filters = _load_image_filters(filters_file) if filters_file is not None else None
    cases = load_cases(roots, rules)[:limit]
    if not cases:
        typer.echo("error: no eval cases found", err=True)
        raise typer.Exit(code=1)
    store = FixtureStore(fixtures / config.prompt_version)
    run_id = bind_run_id()
    ledger = None
    batch_usd = 0.0
    transport: Transport = ReplayTransport(store)
    if client is not None:
        ledger = BudgetLedger(
            settings.budget_ledger_path, Limits(monthly_budget_usd=settings.monthly_budget_usd)
        )
        transport = RecordingTransport(SDKTransport(client), store, overwrite=rerecord)
        if batch:
            batch_usd = _record_first_reads(
                cases, modes, config, store, client, ledger, run_id, strong_every, max_cost, filters
            )

    run = run_eval(
        cases,
        modes,
        transport,
        config,
        rules,
        ledger=ledger,
        repeat=repeat,
        strong_cases=default_strong_subset(cases, strong_every),
        max_cost_usd=max_cost if record else None,
        live=record,
        run_id=run_id,
        filters=filters,
        batch_usd=batch_usd,
    )
    text = render_report(run, details=details)
    typer.echo(text)
    if report_dir is not None:
        typer.echo(f"Report written to {write_report(run, report_dir, details=details)}")
    if plots is not None:
        for path in _write_eval_plots(run, plots):
            typer.echo(f"Chart written to {path}")
    if all(r.extraction is None for r in run.results):
        typer.echo("No board was read. Record responses with `wbcal eval --record`.", err=True)
        raise typer.Exit(code=1)
    unread = [r for r in run.results if r.extraction is None]
    if require_all and unread:
        typer.echo(
            f"{len(unread)} board read(s) failed or had no recording. "
            "Record responses with `wbcal eval --record`.",
            err=True,
        )
        raise typer.Exit(code=1)


DEFAULT_TEST_CASES = Path("test_cases")


@app.command(name="eval-grid")
def eval_grid(
    case: Annotated[
        list[Path] | None,
        typer.Option(
            "--case",
            help="Test case folder or eval dataset (repeatable). Default: every test case "
            "under test_cases/.",
        ),
    ] = None,
    model: Annotated[
        list[str] | None,
        typer.Option(
            "--model", help="First-read models (repeatable). Default: Haiku, Sonnet, Opus."
        ),
    ] = None,
    effort: Annotated[
        list[str] | None,
        typer.Option(
            "--effort", help="First-read efforts (repeatable). Default: low, medium, high."
        ),
    ] = None,
    strategy: Annotated[
        str,
        typer.Option("--strategy", help="With --escalate: model (default), effort or region."),
    ] = "model",
    thinking: Annotated[
        str,
        typer.Option(
            "--thinking",
            help="summarized (default): keep a readable summary of each read's reasoning in "
            "the raw records; omitted: the API default. Same cost; different recordings.",
        ),
    ] = "summarized",
    escalate: Annotated[
        bool,
        typer.Option(
            "--escalate",
            help="Run each cell as the first read of a two-tier read that may escalate. "
            "Default: each model-effort pair on its own, never escalated.",
        ),
    ] = False,
    fixtures: Annotated[
        Path, typer.Option("--fixtures", help="Recorded responses folder.")
    ] = DEFAULT_FIXTURES,
    record: Annotated[
        bool,
        typer.Option("--record", help="Call Claude for requests not yet recorded (costs money)."),
    ] = False,
    rerecord: Annotated[
        bool, typer.Option("--rerecord", help="With --record, replace existing recordings.")
    ] = False,
    repeat: Annotated[int, typer.Option("--repeat", min=1, help="Reads per board per cell.")] = 1,
    max_cost: Annotated[
        float,
        typer.Option("--max-cost", min=0.0, help="Stop recording past this many dollars."),
    ] = 3.0,
    report_dir: Annotated[
        Path | None,
        typer.Option("--report-dir", help="Write the matrices here (.md, .csv, .json)."),
    ] = None,
    plots: Annotated[
        Path | None,
        typer.Option("--plots", file_okay=False, help="Write accuracy and cost heatmaps here."),
    ] = None,
    filters_file: Annotated[
        Path | None,
        typer.Option("--filters", exists=True, dir_okay=False, help="Apply these image filters."),
    ] = None,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Accuracy and cost of every model x effort pair, each read on its own.

    Prints two 3x3 matrices (rows: Haiku, Sonnet, Opus; columns: low, medium, high effort). Each
    cell is that model at that effort with no escalation; use --repeat to see how reads vary.
    With --escalate each cell is instead the first read of a two-tier read. Replays recordings
    unless --record is given.
    """
    from typing import cast

    from wbcal.budget import BudgetLedger, Limits, cost_of
    from wbcal.config import Effort, EscalationStrategy, ThinkingDisplay
    from wbcal.evals.cases import load_cases
    from wbcal.evals.grid import (
        GRID_EFFORTS,
        GRID_MODELS,
        GridCell,
        render_grid,
        run_grid,
        write_grid,
        write_grid_plots,
    )
    from wbcal.extract import ExtractorConfig
    from wbcal.extract.claude import ESTIMATE_USAGE
    from wbcal.extract.transport import (
        FixtureStore,
        RecordingTransport,
        ReplayTransport,
        SDKTransport,
        Transport,
    )
    from wbcal.log import bind_run_id, configure_logging
    from wbcal.rules import RuleConfig

    configure_logging(level="WARNING")
    if rerecord and not record:
        typer.echo("error: --rerecord needs --record", err=True)
        raise typer.Exit(code=2)
    efforts = tuple(effort or GRID_EFFORTS)
    valid = ("low", "medium", "high", "xhigh", "max")
    if bad := [e for e in efforts if e not in valid]:
        typer.echo(f"error: unknown effort {', '.join(bad)} (use {', '.join(valid)})", err=True)
        raise typer.Exit(code=2)
    try:
        escalation = EscalationStrategy(strategy)
    except ValueError:
        typer.echo("error: --strategy must be model, effort or region", err=True)
        raise typer.Exit(code=2) from None
    if thinking not in ("summarized", "omitted"):
        typer.echo("error: --thinking must be summarized or omitted", err=True)
        raise typer.Exit(code=2)
    models = tuple(model or GRID_MODELS)
    settings = load_settings(env_file)
    client: Anthropic | None = None
    if record:
        settings, client = _client(env_file)
    rules = RuleConfig.from_settings(settings)
    config = ExtractorConfig.from_settings(settings)
    roots = list(case or [DEFAULT_TEST_CASES])
    missing = [str(root) for root in roots if not root.exists()]
    if missing:
        typer.echo(f"error: test case not found: {', '.join(missing)}", err=True)
        raise typer.Exit(code=2)
    cases = load_cases(roots, rules)
    if not cases:
        typer.echo("error: no test cases found", err=True)
        raise typer.Exit(code=1)
    filters = _load_image_filters(filters_file) if filters_file is not None else None
    store = FixtureStore(fixtures / config.prompt_version)
    run_id = bind_run_id()
    ledger = None
    transport: Transport = ReplayTransport(store)
    if client is not None:
        ledger = BudgetLedger(
            settings.budget_ledger_path, Limits(monthly_budget_usd=settings.monthly_budget_usd)
        )
        transport = RecordingTransport(SDKTransport(client), store, overwrite=rerecord)
        first_reads = sum(cost_of(ESTIMATE_USAGE, m) for m in models) * len(efforts)
        typer.echo(
            f"Recording up to {len(models) * len(efforts)} cells x {len(cases) * repeat} "
            f"read(s); rough estimate ${first_reads * len(cases) * repeat:.2f}"
            + (" plus escalations" if escalate else "")
            + f", capped at ${max_cost:.2f}."
        )

    def progress(cell: GridCell) -> None:
        t = cell.totals
        typer.echo(
            f"  {cell.model:<20} {cell.effort:<7} F1 {t.f1:.3f}  "
            f"${cell.cost_per_board:.4f}/board  escalated {cell.escalated}/{len(cell.read)}"
            + (f"  ({cell.failed} failed)" if cell.failed else ""),
            err=True,
        )

    grid = run_grid(
        cases,
        transport,
        config,
        rules,
        models=models,
        efforts=cast("tuple[Effort, ...]", efforts),
        strategy=escalation,
        escalate=escalate,
        thinking_display=cast("ThinkingDisplay", thinking),
        ledger=ledger,
        repeat=repeat,
        max_cost_usd=max_cost if record else None,
        live=record,
        run_id=run_id,
        filters=filters,
        on_cell=progress,
    )
    typer.echo(render_grid(grid))
    if report_dir is not None:
        for path in write_grid(grid, report_dir):
            typer.echo(f"Written {path}")
    if plots is not None:
        for path in write_grid_plots(grid, plots):
            typer.echo(f"Chart written to {path}")
    if all(not c.read for c in grid.cells):
        typer.echo("No board was read. Record responses with `wbcal eval-grid --record`.", err=True)
        raise typer.Exit(code=1)


def _write_eval_plots(run: EvalRun, folder: Path) -> list[Path]:
    import cv2

    from wbcal.evals.charts import (
        escalation_cost_bars,
        escalation_rows,
        frontier_points,
        plot_cost_breakdown,
        plot_escalations,
        plot_frontier,
    )

    folder.mkdir(parents=True, exist_ok=True)
    stamp = f"{run.started.date().isoformat()}-{run.config.prompt_version}"
    charts = [(f"{stamp}-frontier.png", plot_frontier(frontier_points(run)))]
    if any(m.is_tiered for m in run.modes):
        charts += [
            (f"{stamp}-escalations.png", plot_escalations(escalation_rows(run))),
            (
                f"{stamp}-escalation-cost.png",
                plot_cost_breakdown(escalation_cost_bars(run), title="Mean cost of one escalation"),
            ),
        ]
    written = []
    for name, image in charts:
        path = folder / name
        cv2.imwrite(str(path), image)
        written.append(path)
    return written


@app.command(name="plot-cost")
def plot_cost(
    traces: Annotated[
        list[Path],
        typer.Argument(help="Reading traces (from --save or WBCAL_SAVE_READINGS).", exists=True),
    ],
    out: Annotated[Path, typer.Option("--out", help="Image to write (.png or .jpg).")],
) -> None:
    """Chart what each traced reading cost, split by kind of token. Offline."""
    import cv2

    from wbcal.evals.charts import plot_cost_breakdown, trace_cost_bar
    from wbcal.extract.trace import load_trace

    bars = []
    for path in traces:
        try:
            trace = load_trace(path)
        except ValueError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        strategy = trace.data["response"].get("escalation_strategy")
        label = f"{trace.tier}" + (f" ({strategy})" if strategy else "")
        bars.append(trace_cost_bar(label, trace.calls))
    if not cv2.imwrite(str(out), plot_cost_breakdown(bars, title="Cost of each reading")):
        typer.echo(f"error: could not write {out} (use .png or .jpg)", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Chart written to {out}: {len(bars)} reading(s).")


def _record_first_reads(
    cases: list[EvalCase],
    modes: list[TierMode],
    config: ExtractorConfig,
    store: FixtureStore,
    client: Anthropic,
    ledger: BudgetLedger,
    run_id: str,
    strong_every: int,
    max_cost: float,
    filters: ImageFilters | None = None,
) -> float:
    """Batch the first reads within ``max_cost`` dollars; return what they cost."""
    from wbcal.evals.batch import record_batch
    from wbcal.evals.runner import default_strong_subset
    from wbcal.extract import Tier, TierMode
    from wbcal.extract.image import prepare_image
    from wbcal.extract.request import ClaudeRequest

    strong_cases = default_strong_subset(cases, strong_every)
    tiers = set()
    if any(m is TierMode.FAST_ONLY or m.is_tiered for m in modes):
        tiers.add(Tier.FAST)
    if TierMode.STRONG_ONLY in modes:
        tiers.add(Tier.STRONG)
    requests = []
    for case in cases:
        image = prepare_image(case.image, filters=filters)
        for tier in tiers:
            if tier is Tier.STRONG and case.name not in strong_cases:
                continue
            settings = config.tier(tier)
            requests.append(
                ClaudeRequest(
                    model=settings.model,
                    effort=settings.effort,
                    image=image,
                    today=case.today,
                    timezone=config.timezone,
                    prompt_version=config.prompt_version,
                    thinking_display=config.thinking_display,
                )
            )
    typer.echo(f"Submitting up to {len(requests)} first reads as Message Batches...")
    outcome = record_batch(
        requests, client, store, ledger=ledger, run_id=run_id, max_cost_usd=max_cost
    )
    typer.echo(f"Recorded {outcome.recorded} batched responses for ${outcome.cost_usd:.4f}.")
    if outcome.skipped:
        typer.echo(f"Skipped {outcome.skipped} first reads: they might cross the cost cap.")
    return outcome.cost_usd


# ---------------------------------------------------------------- Phase 4: the pipeline

DEFAULT_SIMULATIONS = Path("tests/data/simulations")


def _simulation_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths or [DEFAULT_SIMULATIONS]:
        if path.is_dir():
            files += sorted(path.glob("*.yaml"))
        elif path.is_file():
            files.append(path)
        else:
            typer.echo(f"error: no such file or folder: {path}", err=True)
            raise typer.Exit(code=2)
    return files


@app.command()
def simulate(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="Simulation YAML files or folders (default: tests/data/simulations)."),
    ] = None,
    direct: Annotated[
        bool,
        typer.Option(
            "--direct", help="Write to the calendar directly, not through the MCP server."
        ),
    ] = False,
    checkpoint: Annotated[
        Path | None,
        typer.Option("--checkpoint", help="SQLite checkpoint file (default: in memory)."),
    ] = None,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Only print pass or fail.")] = False,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Run end-to-end simulations of the pipeline. Offline and free: no camera, Claude or Google."""
    from contextlib import ExitStack

    from wbcal.log import configure_logging
    from wbcal.pipeline import sqlite_checkpointer
    from wbcal.rules import RuleConfig
    from wbcal.sim import Simulation, run_simulation

    configure_logging(level="WARNING")
    rules = RuleConfig.from_settings(load_settings(env_file))
    failed = 0
    for path in _simulation_files(paths or []):
        sim = Simulation.load(path)
        with ExitStack() as stack:
            saver = (
                stack.enter_context(sqlite_checkpointer(checkpoint / f"{sim.name}.sqlite"))
                if checkpoint is not None
                else None
            )
            report = run_simulation(sim, rules=rules, via_mcp=not direct, checkpointer=saver)
        failed += not report.passed
        verdict = "PASS" if report.passed else "FAIL"
        typer.echo(f"{verdict}  {sim.name}  ({len(report.steps)} steps, "
                   f"{report.claude_calls} scripted Claude calls)")  # fmt: skip
        if not quiet:
            for step in report.steps:
                outcome = step.result.summary() if step.result else ""
                typer.echo(f"   {step.index:>2}. {step.note or 'read'}: {outcome}")
        for failure in report.failures:
            typer.echo(f"   ! {failure}")
    if failed:
        typer.echo(f"{failed} simulation(s) failed.", err=True)
        raise typer.Exit(code=1)


# ---------------------------------------------------------------- Phase 5: setup and the live loop

from wbcal.cli_board import register as _register_board_commands  # noqa: E402
from wbcal.cli_filters import register as _register_filter_commands  # noqa: E402
from wbcal.cli_setup import register as _register_setup_commands  # noqa: E402

_register_setup_commands(app)
_register_filter_commands(app)
_register_board_commands(app)


# ---------------------------------------------------------------- demo video material


class _ConsolePrompter:
    """Questions and pauses on the terminal; ``--yes`` takes every default and never waits."""

    def __init__(self, assume_yes: bool) -> None:
        self.assume_yes = assume_yes

    def confirm(self, question: str, default: bool) -> bool:
        if self.assume_yes:
            typer.echo(f"{question} -> {'yes' if default else 'no'} (--yes)")
            return default
        return typer.confirm(question, default=default)

    def pause(self, message: str) -> None:
        typer.echo(message)
        if not self.assume_yes:
            typer.prompt("Press Enter when ready", default="", show_default=False)

    def say(self, message: str) -> None:
        typer.echo(message)


@app.command()
def demo(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Folder for the material (default demo_materials/<time>)."),
    ] = None,
    source: Annotated[
        str | None,
        typer.Option("--source", help="Camera for the takes (default: WBCAL_FRAME_SOURCE)."),
    ] = None,
    seconds: Annotated[
        float, typer.Option("--seconds", min=5, help="Length of each recorded take.")
    ] = 90.0,
    takes: Annotated[
        Path | None,
        typer.Option("--takes", help="Reuse takes recorded earlier (a previous run's takes/)."),
    ] = None,
    segment: Annotated[
        list[int] | None,
        typer.Option("--segment", min=1, max=7, help="Only this video segment (repeatable)."),
    ] = None,
    grid: Annotated[
        str | None,
        typer.Option("--grid", help="x,y,w,h of the grid in the photo, for the overlays."),
    ] = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Skip every step that calls Claude or Google.")
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Take the default answer to every question.")
    ] = False,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Walk through the demo video's board edits and collect every video, image and log.

    Records each edit with the camera, replays it through the detector and the sync, and files
    the results by video segment with a README index (docs/demo-video.md). Steps that call
    Claude or write to Google Calendar ask first; the whole run costs about $2.
    """
    import datetime as dt

    from wbcal.demo import Demo, DemoOptions

    if grid is not None:
        _parse_crop(grid)
    folder = out or Path("demo_materials") / dt.datetime.now().strftime("%Y%m%d-%H%M")
    options = DemoOptions(
        out=folder,
        env_file=env_file,
        source=source,
        seconds=seconds,
        takes_dir=takes,
        offline=offline,
        segments=frozenset(segment) if segment else DemoOptions(out=folder).segments,
        grid=grid,
        repo=Path(),
    )
    index = Demo(options, _ConsolePrompter(yes)).run()
    typer.echo(f"Done. Open {index}")
