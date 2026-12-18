"""``wbcal filters``: tune, inspect and preview the image filters (docs/image-filters.md)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from wbcal.config import Settings, load_settings
from wbcal.rules import RuleConfig

if TYPE_CHECKING:
    from wbcal.evals.cases import EvalCase
    from wbcal.extract.filter_tuning import CandidateResult
    from wbcal.extract.transport import Transport
    from wbcal.vision.filters import ImageFilters

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
DEFAULT_FIXTURES = Path("tests/data/recorded")

filters_app = typer.Typer(
    help="Image filters applied before Claude reads the board (all off until tuned).",
    no_args_is_help=True,
)


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=code)


def _photo_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.iterdir() if p.suffix.lower() in PHOTO_SUFFIXES)
        elif path.is_file():
            files.append(path)
        else:
            raise _fail(f"no such photo or folder: {path}", code=2)
    return files


def _test_cases(paths: list[Path], rules: RuleConfig) -> list[EvalCase]:
    from wbcal.evals.cases import load_cases

    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise _fail(f"no such test case: {', '.join(missing)}", code=2)
    cases = load_cases(paths, rules)
    real = [c for c in cases if c.kind == "real"]
    if not real:
        raise _fail("no test case found (a folder with <name>.jpg and <name>.truth.yaml)", code=2)
    return real


def _anthropic_transport(settings: Settings) -> Transport:
    """The real API. Tests replace this with a scripted transport."""
    from anthropic import Anthropic

    from wbcal.extract.transport import SDKTransport

    key = settings.anthropic_api_key
    return SDKTransport(Anthropic(api_key=key.get_secret_value()) if key else Anthropic())


def _check_credentials(settings: Settings) -> None:
    from wbcal.doctor import Status, check_anthropic

    check = check_anthropic(settings)
    if check.status is not Status.OK:
        raise _fail(f"{check.detail}. {check.hint}", code=2)


def _candidate_line(
    index: int, candidate: CandidateResult, best: bool, *, scored: bool = False
) -> str:
    status = ""
    if not candidate.complete:
        status = "  (budget ran out part-way; not used)"
    elif candidate.errors:
        status = f"  ({candidate.errors} photo(s) not read)"
    elif best:
        status = "  <- best so far"
    accuracy = ""
    if scored:
        accuracy = (
            f"F1 {candidate.f1:.3f} ({candidate.correct} right, "
            f"{candidate.errors_vs_truth} wrong), "
        )
    return (
        f"  {index:>3}. {candidate.filters.describe():<48} {accuracy}"
        f"tagged {candidate.tagged:>3} of {candidate.events:>3} events, "
        f"${candidate.cost_usd:.4f}{status}"
    )


@filters_app.command("tune")
def tune(
    photos: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Board photos from this camera (files or folders). Take them with "
            "`wbcal capture board1.jpg`; 3-5 photos in different light work best. "
            "Leave out with --test-case."
        ),
    ] = None,
    test_case: Annotated[
        list[Path] | None,
        typer.Option(
            "--test-case",
            help="Tune on a labelled test case instead (e.g. test_cases/test_case_1, "
            "repeatable): filters are chosen for accuracy against its ground truth.",
        ),
    ] = None,
    max_queries: Annotated[
        int | None,
        typer.Option(
            "--max-queries",
            min=0,
            help="Most Claude queries to spend. Asked for when not given.",
        ),
    ] = None,
    today: Annotated[
        str | None,
        typer.Option("--today", help="Date the photos show the board as of (YYYY-MM-DD)."),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Where to save the result. Default: WBCAL_IMAGE_FILTERS_FILE."),
    ] = None,
    min_event_ratio: Annotated[
        float,
        typer.Option(
            "--min-event-ratio",
            min=0.0,
            max=1.0,
            help="A filter must keep this share of the events read without filters.",
        ),
    ] = 0.9,
    min_gain: Annotated[
        int,
        typer.Option("--min-gain", min=1, help="Tags a filter must remove to be kept."),
    ] = 1,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Choose image filters that cut Haiku's [?] and [!] tags. Calls Claude (costs money).

    Only the fast tier (Haiku, never escalated) reads during tuning. The result is saved and
    applied to every image sent to Claude from then on. With --test-case the filters are chosen
    for the fewest missed and extra events against the case's ground truth instead.
    """
    from wbcal.budget import BudgetLedger, Limits, Purpose
    from wbcal.extract import ClaudeExtractor, ExtractorConfig, TierMode
    from wbcal.extract.filter_tuning import (
        FastTierReader,
        QueryCapTransport,
        TuningOptions,
        TuningPhoto,
        candidates_per_pass,
        estimate_query_cost,
        tune_filters,
    )
    from wbcal.extract.image import load_photo
    from wbcal.log import bind_run_id, configure_logging
    from wbcal.vision.filters import save_filters

    configure_logging(level="WARNING")
    settings = load_settings(env_file)
    if bool(photos) == bool(test_case):
        raise _fail("give board photos or --test-case, not both or neither", code=2)
    rules = RuleConfig.from_settings(settings)
    if test_case:
        cases = _test_cases(test_case, rules)
        files = [c.image for c in cases]
        tuning_photos = [TuningPhoto(c.name, load_photo(c.image), c.today, truth=c) for c in cases]
    else:
        files = _photo_files(photos or [])
        if not files:
            raise _fail("no photos found (.jpg, .png)", code=2)
        day = dt.date.fromisoformat(today) if today else dt.datetime.now(settings.tz).date()
        tuning_photos = [TuningPhoto(p.name, load_photo(p), day) for p in files]
    _check_credentials(settings)
    target = out or settings.image_filters_path
    config = ExtractorConfig.from_settings(settings)
    ledger = BudgetLedger(
        settings.budget_ledger_path, Limits(monthly_budget_usd=settings.monthly_budget_usd)
    )

    n = len(tuning_photos)
    estimate = estimate_query_cost(
        config.fast.model,
        ledger_entries=ledger.entries,
        fixtures=DEFAULT_FIXTURES / config.prompt_version,
    )
    full_pass = (1 + candidates_per_pass()) * n
    left = ledger.remaining(dt.datetime.now(settings.tz))
    typer.echo(f"Tuning image filters for the fast tier only: {config.fast.model}.")
    if test_case:
        events = sum(len(p.truth.events) for p in tuning_photos if p.truth is not None)
        typer.echo(
            f"Objective: accuracy against {len(tuning_photos)} test case(s) "
            f"({events} labelled events): fewest missed + extra events."
        )
    typer.echo(
        f"Estimated cost per Claude query: ${estimate.usd_per_query:.4f}, {estimate.source}."
    )
    typer.echo(
        f"Each filter setting is read on all {n} photo(s), one query each "
        "(a date re-ask can add one more per photo)."
    )
    typer.echo(
        f"One full search pass is about {full_pass} queries "
        f"(~${full_pass * estimate.usd_per_query:.2f}). Monthly budget left: ${left:.2f}."
    )
    if max_queries is None:
        max_queries = typer.prompt(
            "Max number of Claude queries to use for tuning (0 cancels)", type=int
        )
    if max_queries <= 0:
        typer.echo("Cancelled; nothing was spent.")
        raise typer.Exit
    if max_queries < n:
        raise _fail(f"need at least {n} queries (one read per photo)", code=2)
    typer.echo(
        f"Using up to {max_queries} queries (at most ~${max_queries * estimate.usd_per_query:.2f})."
    )

    cap = QueryCapTransport(_anthropic_transport(settings), max_queries)
    extractor = ClaudeExtractor(
        cap,
        config,
        rules,
        ledger=ledger,
        purpose=Purpose.TUNE,
        mode=TierMode.FAST_ONLY,
        run_id=bind_run_id(),
    )
    # A test-case photo is read the way `wbcal eval` reads it: no camera crop or corners.
    reader = (
        FastTierReader(extractor, cap)
        if test_case
        else FastTierReader(
            extractor, cap, crop=settings.board_crop, corners=settings.board_corners
        )
    )
    count = 0
    best_tagged: list[int] = []

    def show(candidate: CandidateResult) -> None:
        nonlocal count
        count += 1
        # What "best so far" ranks by: tags, or errors against the truth for a test case.
        key = candidate.errors_vs_truth if test_case else candidate.tagged
        is_best = (
            candidate.complete
            and not candidate.errors
            and (not best_tagged or key < min(best_tagged))
        )
        if candidate.complete and not candidate.errors:
            best_tagged.append(key)
        typer.echo(_candidate_line(count, candidate, is_best, scored=bool(test_case)))

    try:
        result = tune_filters(
            tuning_photos,
            reader,
            TuningOptions(
                min_event_ratio=min_event_ratio,
                min_gain=min_gain,
                objective="accuracy" if test_case else "tags",
            ),
            on_candidate=show,
            queries_used=lambda: cap.used,
        )
    except KeyboardInterrupt:
        typer.echo(f"\nStopped after {cap.used} queries; nothing was saved.")
        raise typer.Exit(code=130) from None

    typer.echo(
        f"Stopped: {result.stopped_because}. Used {result.queries_used} queries, "
        f"${result.cost_usd:.4f}."
    )
    if result.baseline is None or result.best is None:
        raise _fail("no usable baseline reading, so nothing was saved")
    chosen = result.chosen
    base, best = result.baseline, result.best
    if test_case:
        if chosen.is_identity:
            typer.echo(
                f"No filter beat the plain image (F1 {base.f1:.3f}, "
                f"{base.errors_vs_truth} wrong); filters stay off."
            )
        else:
            typer.echo(
                f"Best: {chosen.describe()}: F1 {best.f1:.3f}, {best.errors_vs_truth} wrong, "
                f"{best.tagged} tagged (without filters: F1 {base.f1:.3f}, "
                f"{base.errors_vs_truth} wrong, {base.tagged} tagged)."
            )
    elif chosen.is_identity:
        typer.echo(f"No filter beat the plain image ({base.tagged} tagged); filters stay off.")
    else:
        typer.echo(
            f"Best: {chosen.describe()}: {best.tagged} tagged events "
            f"(without filters: {base.tagged})."
        )
    summary = result.summary()
    summary.update(
        model=config.fast.model,
        effort=config.fast.effort,
        prompt_version=config.prompt_version,
        photos=[p.name for p in tuning_photos],
        test_cases=[str(p) for p in test_case or []],
        max_queries=max_queries,
    )
    save_filters(target, chosen, summary)
    typer.echo(f"Saved to {target}. Every image sent to Claude now uses these settings.")
    typer.echo(f"See what Claude gets: wbcal filters preview {files[0]} --out filtered.jpg")


@filters_app.command("show")
def show_filters(
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Show the image filters in use and how they were chosen. Offline."""
    from wbcal.vision.filters import FilterFileError, load_filters, read_filter_file

    settings = load_settings(env_file)
    path = settings.image_filters_path
    if not path.is_file():
        typer.echo(f"No filter file at {path}: images are sent as captured.")
        typer.echo("Run `wbcal filters tune <photos>` to choose filters.")
        return
    try:
        filters = load_filters(path)
    except FilterFileError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{path}: {filters.describe()}")
    tuning = read_filter_file(path).get("tuning")
    if isinstance(tuning, dict):
        typer.echo(
            f"Tuned on {len(tuning.get('photos', []))} photo(s) with {tuning.get('model')}: "
            f"{tuning.get('baseline_tagged')} tagged without filters, "
            f"{tuning.get('best_tagged')} with; {tuning.get('queries_used')} queries, "
            f"${tuning.get('cost_usd', 0):.4f}."
        )


@filters_app.command("preview")
def preview(
    photo: Annotated[Path, typer.Argument(help="A board photo.", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", help="Where to write the filtered JPEG.")],
    filters_file: Annotated[
        Path | None,
        typer.Option("--filters", help="Filter file to use. Default: WBCAL_IMAGE_FILTERS_FILE."),
    ] = None,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Write the exact image Claude would be sent for PHOTO. Offline and free."""
    from wbcal.extract.image import prepare_image
    from wbcal.vision.filters import FilterFileError, load_filters

    settings = load_settings(env_file)
    path = filters_file or settings.image_filters_path
    try:
        filters: ImageFilters = load_filters(path)
    except FilterFileError as exc:
        raise _fail(str(exc)) from exc
    image = prepare_image(
        photo, crop=settings.board_crop, corners=settings.board_corners, filters=filters
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(image.data)
    typer.echo(f"Wrote {out} ({image.width}x{image.height}), filters: {filters.describe()}.")


def register(app: typer.Typer) -> None:
    app.add_typer(filters_app, name="filters")
