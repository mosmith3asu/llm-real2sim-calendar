"""Setup and live commands: ``wbcal init``, ``auth google``, ``calendars ...``, ``run``, ``status``.

Registered on the main app by :func:`register` (see :mod:`wbcal.cli`).
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from wbcal.config import (
    CalendarBackendKind,
    GoogleScopeMode,
    Settings,
    guess_timezone,
    load_settings,
)
from wbcal.doctor import Status

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver

    from wbcal.calendar.base import CalendarBackend
    from wbcal.calendar.google import GoogleCalendars
    from wbcal.live.dryrun import DryRunCalendar, RecordingCalendar
    from wbcal.pipeline import RunResult
    from wbcal.vision.filters import ImageFilters

ENV_TEMPLATE = Path(".env.example")
CALENDAR_ID_KEY = "WBCAL_CALENDAR_ID"
GUIDE = "docs/setup/google-calendar.md"
EnvFileOption = Annotated[Path, typer.Option("--env-file", help="Settings file to use and update.")]

auth_app = typer.Typer(help="Sign in to the services wbcal uses.", no_args_is_help=True)
calendars_app = typer.Typer(
    help="Choose the Google calendar events are written to.", no_args_is_help=True
)


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=code)


def _google_settings(env_file: Path) -> Settings:
    settings = load_settings(env_file)
    if settings.calendar_backend is not CalendarBackendKind.GOOGLE:
        raise _fail(
            f"WBCAL_CALENDAR_BACKEND is {settings.calendar_backend.value}; set it to google "
            f"in {env_file} to use Google Calendar."
        )
    return settings


def _calendars(settings: Settings) -> GoogleCalendars:
    from wbcal.calendar.factory import BackendUnavailableError, google_service
    from wbcal.calendar.google import GoogleCalendars

    try:
        return GoogleCalendars(google_service(settings))
    except BackendUnavailableError as exc:
        raise _fail(str(exc), code=2) from exc


def _save_calendar_id(env_file: Path, calendar_id: str) -> None:
    from wbcal.envfile import set_values

    set_values(env_file, {CALENDAR_ID_KEY: calendar_id}, template=ENV_TEMPLATE)
    typer.echo(f"Saved {CALENDAR_ID_KEY} in {env_file}.")


# ---------------------------------------------------------------------------- auth


@auth_app.command("google")
def auth_google(
    no_browser: Annotated[
        bool,
        typer.Option(
            "--no-browser", help="Print the sign-in link instead of opening a browser (headless)."
        ),
    ] = False,
    port: Annotated[
        int,
        typer.Option(
            "--port",
            min=0,
            max=65535,
            help="Local port for Google's redirect (0 = any). Fix it for an SSH port forward.",
        ),
    ] = 0,
    force: Annotated[
        bool, typer.Option("--force", help="Sign in again even if a valid token exists.")
    ] = False,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Sign in to Google Calendar (a browser window opens) and save the token."""
    from wbcal.calendar.google_auth import (
        GoogleAuthError,
        authorize,
        load_credentials,
        scopes_for,
    )

    settings = load_settings(env_file)
    if not force and settings.google_token_file.is_file():
        try:
            load_credentials(settings)
        except GoogleAuthError as exc:
            typer.echo(f"The saved sign-in can't be used ({exc}). Signing in again.")
        else:
            typer.echo(
                f"Already signed in ({settings.google_token_file}). Use --force to sign in again."
            )
            _next_step_after_auth(settings)
            return
    scopes = ", ".join(s.rsplit("/", 1)[-1] for s in scopes_for(settings.google_scope_mode))
    typer.echo(f"Asking Google for: {scopes} (WBCAL_GOOGLE_SCOPE_MODE="
               f"{settings.google_scope_mode.value}).")  # fmt: skip
    if no_browser:
        typer.echo(
            "On a headless machine, forward the port first, e.g. "
            f"`ssh -L {port or 8765}:localhost:{port or 8765} <this-host>`, and run with "
            f"--port {port or 8765}."
        )
    try:
        authorize(settings, open_browser=not no_browser, port=port)
    except GoogleAuthError as exc:
        raise _fail(str(exc), code=2) from exc
    typer.echo(f"Signed in. Token saved to {settings.google_token_file} (keep it private).")
    _next_step_after_auth(settings)


def _next_step_after_auth(settings: Settings) -> None:
    if settings.calendar_id:
        typer.echo("Next: `wbcal doctor --online` checks the calendar end to end.")
    elif settings.google_scope_mode is GoogleScopeMode.APP_CREATED:
        typer.echo('Next: `wbcal calendars create "Whiteboard"` makes the calendar to sync to.')
    else:
        typer.echo('Next: `wbcal calendars list`, then `wbcal calendars use "<name>"`.')


# ---------------------------------------------------------------------------- calendars


@calendars_app.command("create")
def calendars_create(
    name: Annotated[str, typer.Argument(help="Name of the new calendar, e.g. Whiteboard.")],
    force: Annotated[
        bool,
        typer.Option("--force", help="Create a new one even if WBCAL_CALENDAR_ID already works."),
    ] = False,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Create a new calendar for the whiteboard and make it the target (recommended)."""
    from wbcal.calendar.base import CalendarError

    settings = _google_settings(env_file)
    with _calendars(settings) as calendars:
        if settings.calendar_id and not force:
            try:
                current = calendars.get(settings.calendar_id)
            except CalendarError:
                current = None
            if current is not None:
                raise _fail(
                    f"{CALENDAR_ID_KEY} already points at {current.name!r}. "
                    "Use --force to create another calendar anyway."
                )
        description = "Synced from a whiteboard calendar by wbcal. Events you add here are kept."
        try:
            created = calendars.create(name.strip(), settings.timezone, description)
        except CalendarError as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Created calendar {created.name!r} ({settings.timezone}).")
    typer.echo(f"  ID: {created.id}")
    _save_calendar_id(env_file, created.id)
    typer.echo("It shows up in Google Calendar like any other calendar; you can share it.")


@calendars_app.command("use")
def calendars_use(
    name_or_id: Annotated[str, typer.Argument(help="A calendar name or a calendar ID.")],
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Make an existing calendar the target, by name (needs scope mode owned) or by ID."""
    from wbcal.calendar.base import CalendarError

    settings = _google_settings(env_file)
    with _calendars(settings) as calendars:
        looks_like_id = "@" in name_or_id or name_or_id == "primary"
        try:
            if looks_like_id:
                chosen = calendars.get(name_or_id)
            else:
                if settings.google_scope_mode is GoogleScopeMode.APP_CREATED:
                    raise _fail(
                        "finding a calendar by name needs WBCAL_GOOGLE_SCOPE_MODE=owned (the "
                        "default scope can't list your calendars). Pass the calendar ID "
                        f"instead, or use `wbcal calendars create`. See {GUIDE}, step 5."
                    )
                matches = calendars.find(name_or_id)
                if not matches:
                    raise _fail(f"no calendar named {name_or_id!r}. See `wbcal calendars list`.")
                if len(matches) > 1:
                    ids = ", ".join(m.id for m in matches)
                    raise _fail(
                        f"{len(matches)} calendars are named {name_or_id!r}; pass an ID: {ids}"
                    )
                chosen = matches[0]
        except CalendarError as exc:
            raise _fail(str(exc)) from exc
    if chosen.writable is False:
        raise _fail(
            f"you are {chosen.access_role!r} on {chosen.name!r}, not its owner; the app can only "
            "write to calendars you own."
        )
    if chosen.primary or name_or_id == "primary":
        typer.echo(
            "Note: this is your main calendar. Only events the app creates are ever changed, "
            "but a dedicated calendar is easier to hide or share."
        )
    typer.echo(f"Using calendar {chosen.name!r}.")
    _save_calendar_id(env_file, chosen.id)


@calendars_app.command("list")
def calendars_list(env_file: EnvFileOption = Path(".env")) -> None:
    """List calendars you could sync to and show which one is configured."""
    from wbcal.calendar.base import CalendarError

    settings = _google_settings(env_file)
    with _calendars(settings) as calendars:
        try:
            if settings.google_scope_mode is GoogleScopeMode.APP_CREATED:
                typer.echo(
                    "With the default scope the app can't see your other calendars, only the ones "
                    "it created. Set WBCAL_GOOGLE_SCOPE_MODE=owned to pick an existing calendar."
                )
                if settings.calendar_id:
                    info = calendars.get(settings.calendar_id)
                    typer.echo(f"* {info.name}  ({info.id})  [configured]")
                else:
                    typer.echo(
                        'No calendar configured yet: run `wbcal calendars create "Whiteboard"`.'
                    )
                return
            listed = calendars.list_all()
        except CalendarError as exc:
            raise _fail(str(exc)) from exc
    for info in sorted(listed, key=lambda c: (not c.primary, c.name.casefold())):
        mark = "*" if info.id == settings.calendar_id else " "
        notes = [info.access_role or "?"]
        if info.primary:
            notes.append("main")
        if info.id == settings.calendar_id:
            notes.append("configured")
        if info.writable is False:
            notes.append("can't write")
        typer.echo(f"{mark} {info.name}  ({info.id})  [{', '.join(notes)}]")
    if not settings.calendar_id:
        typer.echo('Pick one with `wbcal calendars use "<name>"`.')


# ---------------------------------------------------------------------------- init


def _ask(prompt: str, default: str, assume_yes: bool) -> str:
    if assume_yes:
        return default
    return str(typer.prompt(prompt, default=default)).strip()


def _confirm(prompt: str, assume_yes: bool, default: bool = True) -> bool:
    return default if assume_yes else typer.confirm(prompt, default=default)


def init(
    timezone: Annotated[
        str | None, typer.Option("--timezone", help="IANA timezone, e.g. America/Phoenix.")
    ] = None,
    backend: Annotated[
        CalendarBackendKind | None,
        typer.Option("--backend", help="google, or memory to try it without a calendar."),
    ] = None,
    calendar_name: Annotated[
        str | None,
        typer.Option("--calendar-name", help="Create a calendar with this name if none is set."),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Accept the defaults; don't ask questions.")
    ] = False,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print the Google sign-in link instead.")
    ] = False,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Set up wbcal on this machine, step by step. Safe to run again at any time."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from wbcal.doctor import check_anthropic, run_checks, worst
    from wbcal.envfile import read_value, set_values

    typer.echo(f"Setting up wbcal in {Path.cwd()}\n")
    # 1. Settings file
    if env_file.is_file():
        typer.echo(f"[1/5] Using the existing {env_file}.")
    else:
        set_values(env_file, {}, template=ENV_TEMPLATE)
        source = ENV_TEMPLATE if ENV_TEMPLATE.is_file() else "defaults"
        typer.echo(f"[1/5] Created {env_file} from {source}.")
    # 2. Timezone
    current_tz = read_value(env_file, "WBCAL_TIMEZONE") or guess_timezone()
    tz = timezone or _ask("[2/5] Your timezone (IANA name)", current_tz, yes)
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise _fail(f"unknown timezone {tz!r}; use a name like America/Phoenix") from exc
    set_values(env_file, {"WBCAL_TIMEZONE": tz}, template=ENV_TEMPLATE)
    typer.echo(f"[2/5] Timezone: {tz}")
    # 3. Calendar backend
    current_backend = read_value(env_file, "WBCAL_CALENDAR_BACKEND") or "google"
    kind = backend or CalendarBackendKind(
        _ask("[3/5] Calendar (google, or memory to try without one)", current_backend, yes)
    )
    set_values(env_file, {"WBCAL_CALENDAR_BACKEND": kind.value}, template=ENV_TEMPLATE)
    typer.echo(f"[3/5] Calendar backend: {kind.value}")
    settings = load_settings(env_file)
    # 4. Claude
    claude = check_anthropic(settings)
    if claude.status is Status.OK:
        typer.echo(f"[4/5] Claude: {claude.detail}")
    else:
        typer.echo(f"[4/5] Claude: {claude.detail}. {claude.hint}")
    # 5. Google
    if kind is CalendarBackendKind.GOOGLE:
        _init_google(settings, env_file, calendar_name, yes, no_browser)
    else:
        typer.echo("[5/5] Google Calendar: skipped (memory backend).")
    typer.echo("\nChecking everything:")
    checks = run_checks(env_file)
    for check in checks:
        typer.echo(f"  [{check.status.value}] {check.name}: {check.detail}")
    if worst(checks) is Status.OK:
        typer.echo("\nAll set. Try `wbcal run --dry-run` to see what would be written.")
    else:
        typer.echo("\nFix the items above, then run `wbcal init` again (it keeps what's done).")


def _init_google(
    settings: Settings, env_file: Path, calendar_name: str | None, yes: bool, no_browser: bool
) -> None:
    from wbcal.calendar.google_auth import (
        GoogleAuthError,
        authorize,
        check_client_secrets,
        load_credentials,
    )

    try:
        check_client_secrets(settings.google_client_secrets)
    except GoogleAuthError as exc:
        typer.echo(f"[5/5] Google Calendar: {exc}")
        typer.echo(f"      Follow {GUIDE} (about 10 minutes, once), then run `wbcal init` again.")
        return
    try:
        load_credentials(settings)
        typer.echo("[5/5] Google: signed in.")
    except GoogleAuthError as exc:
        typer.echo(f"[5/5] Google: {exc}")
        if not _confirm("      Sign in to Google now?", yes):
            return
        try:
            authorize(settings, open_browser=not no_browser)
        except GoogleAuthError as auth_exc:
            typer.echo(f"      error: {auth_exc}")
            return
        typer.echo("      Signed in.")
    if settings.calendar_id:
        typer.echo(f"      Target calendar: {settings.calendar_id}")
        return
    if settings.google_scope_mode is GoogleScopeMode.OWNED:
        typer.echo('      Pick one: `wbcal calendars list`, then `wbcal calendars use "<name>"`.')
        return
    name = calendar_name or _ask("      Name of the new calendar to sync to", "Whiteboard", yes)
    calendars_create(name, force=False, env_file=env_file)


# ---------------------------------------------------------------------------- run


@contextmanager
def _checkpointer(settings: Settings, dry_run: bool) -> Iterator[BaseCheckpointSaver[Any]]:
    """The real checkpoint file; for a dry run a throwaway copy of it; for the in-memory
    calendar a throwaway empty one.

    The in-memory calendar starts empty in every process, so its "what the app last wrote"
    (S3) must not outlive the process, and must never mix with a real calendar's: a soak test
    with ``WBCAL_CALENDAR_BACKEND=memory`` would otherwise make the later live run think the
    user deleted everything it "wrote" (Phase 6 rollout).
    """
    import shutil
    import tempfile

    from wbcal.pipeline import sqlite_checkpointer

    memory = settings.calendar_backend is CalendarBackendKind.MEMORY
    if not dry_run and not memory:
        with sqlite_checkpointer(settings.checkpoint_path) as saver:
            yield saver
        return
    with tempfile.TemporaryDirectory(prefix="wbcal-dry-run-") as tmp:
        copy = Path(tmp) / "pipeline.sqlite"
        if not memory and settings.checkpoint_path.is_file():
            shutil.copyfile(settings.checkpoint_path, copy)
        with sqlite_checkpointer(copy) as saver:
            yield saver


def _print_result(
    trigger: str,
    result: RunResult,
    dry: DryRunCalendar | None,
    wrote: RecordingCalendar | None = None,
) -> None:
    """One summary line, then each write: what a dry run would do, or what ``--once`` did."""
    stamp = dt.datetime.now().strftime("%H:%M:%S")
    typer.echo(f"{stamp}  {trigger:<7} {result.summary(dry_run=dry is not None)}")
    if dry is not None:
        for write in dry.take_writes():
            typer.echo(f"           would {write.describe()}")
    if wrote is not None:
        for write in wrote.take_writes():
            typer.echo(f"           wrote {write.describe()}")


def run(
    source: Annotated[
        str | None,
        typer.Option(
            "--source",
            help="Override the camera: video file, photo folder, scenario .yaml, webcam[:N] or "
            "picamera[:N].",
        ),
    ] = None,
    once: Annotated[
        Path | None,
        typer.Option("--once", help="Read this one photo, sync, and exit.", exists=True),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Read the board and print the plan; write nothing."),
    ] = False,
    direct: Annotated[
        bool, typer.Option("--direct", help="Write to the calendar directly, not through MCP.")
    ] = False,
    max_reads: Annotated[
        int | None, typer.Option("--max-reads", min=1, help="Stop after this many readings.")
    ] = None,
    interval: Annotated[
        float,
        typer.Option(
            "--interval", min=0.01, help="Seconds between photos when --source is a folder."
        ),
    ] = 1.0,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Watch the board and keep the calendar in sync (calls Claude, which costs money)."""
    from wbcal.calendar.base import CalendarError
    from wbcal.calendar.factory import open_backend
    from wbcal.cli import _client
    from wbcal.log import configure_logging

    settings, client = _client(env_file)
    configure_logging(json=settings.log_format == "json")
    try:
        backend: CalendarBackend = open_backend(settings)
    except CalendarError as exc:
        raise _fail(str(exc), code=2) from exc
    with _closing_backend(backend):
        _run(settings, client, backend, source, once, dry_run, direct, max_reads, interval)


@contextmanager
def _closing_backend(backend: CalendarBackend) -> Iterator[CalendarBackend]:
    """Close the backend's network connections when the block ends, however it ends."""
    from wbcal.calendar.factory import close_backend

    try:
        yield backend
    finally:
        close_backend(backend)


def _run(
    settings: Settings,
    client: Any,
    backend: CalendarBackend,
    source: str | None,
    once: Path | None,
    dry_run: bool,
    direct: bool,
    max_reads: int | None,
    interval: float = 1.0,
) -> None:
    from wbcal.budget import BudgetLedger, Limits, Purpose
    from wbcal.calendar.base import CalendarError
    from wbcal.calendar.mcp_client import mcp_calendar
    from wbcal.extract import ClaudeExtractor, ExtractorConfig, TierMode
    from wbcal.extract.image import prepare_image
    from wbcal.extract.transport import SDKTransport
    from wbcal.live import (
        DryRunCalendar,
        HealthMonitor,
        LiveLoop,
        LoopConfig,
        LoopStatus,
        RecordingCalendar,
        prune_checkpoints,
        prune_images,
    )
    from wbcal.live.service import Heartbeat, SystemdNotifier
    from wbcal.live.status import now_iso
    from wbcal.pipeline import Pipeline, PipelineConfig, tracing_callbacks
    from wbcal.rules import RuleConfig
    from wbcal.sources import CameraOptions, open_source, source_from_settings
    from wbcal.vision.board import resolve_region
    from wbcal.vision.detector import ChangeDetector, params_from_settings
    from wbcal.vision.frames import Frame, FrameSource, FrameSourceError

    tz = settings.tz

    def clock() -> dt.datetime:
        return dt.datetime.now(tz)

    dry = DryRunCalendar(backend) if dry_run else None
    # --once lists what it wrote, so the user can find the events in Google Calendar.
    wrote = RecordingCalendar(backend) if once is not None and dry is None else None
    calendar: CalendarBackend = dry or wrote or backend
    ledger = BudgetLedger(
        settings.budget_ledger_path,
        Limits(
            monthly_budget_usd=settings.monthly_budget_usd,
            min_seconds_between_calls=settings.min_seconds_between_calls,
            max_calls_per_day=settings.max_calls_per_day,
        ),
    )
    rules = RuleConfig.from_settings(settings)
    extractor = ClaudeExtractor(
        SDKTransport(client),
        ExtractorConfig.from_settings(settings),
        rules,
        ledger=ledger,
        purpose=Purpose.LIVE,
        mode=TierMode.TIERED,
        trace_dir=settings.readings_dir if settings.save_readings else None,
    )
    config = PipelineConfig(
        rules=rules,
        confirm_deletes_above=settings.confirm_deletes_above,
        images_dir=settings.images_dir,
        history_path=None if dry_run else settings.history_path,
    )
    label = (
        settings.calendar_backend.value
        if settings.calendar_backend is CalendarBackendKind.MEMORY
        else settings.calendar_id or settings.calendar_backend.value
    )
    if dry_run:
        typer.echo("Dry run: reading the board and the calendar; nothing will be written.")
    image_filters = _image_filters(settings)
    with ExitStack() as stack:
        saver = stack.enter_context(_checkpointer(settings, dry_run))
        view = calendar if direct else stack.enter_context(mcp_calendar(calendar, rules))
        # One checkpoint thread per target calendar: what the app "last wrote" (S3) only means
        # something for the calendar it was written to, so switching calendars starts fresh.
        pipeline = Pipeline(
            extractor,
            view,
            config,
            saver,
            thread_id=f"board:{label}",
            callbacks=tracing_callbacks(settings),
        )
        try:
            if once is not None:
                typer.echo(f"Reading {once}; syncing to {label}.")
                image = prepare_image(
                    once,
                    crop=settings.board_crop,
                    corners=settings.board_corners,
                    filters=image_filters,
                )
                result = pipeline.read(image, clock().date())
                _print_result("photo", result, dry, wrote)
                return
            resumed = pipeline.resume()
            if resumed is not None:
                _print_result("resumed", resumed, dry)
        except CalendarError as exc:
            raise _fail(f"Google Calendar: {exc}") from exc

        def make_source() -> FrameSource:
            if source is not None:
                return open_source(
                    source, interval=interval, camera=CameraOptions.from_settings(settings)
                )
            return source_from_settings(settings)

        params = params_from_settings(settings)

        def make_detector(frame: Frame) -> ChangeDetector:
            return ChangeDetector(
                params, resolve_region(frame.image, settings.board_crop, settings.board_corners)
            )

        def maintenance(now: dt.datetime) -> None:
            prune_images(settings.images_dir, settings.keep_images_days, now)
            prune_images(settings.readings_dir, settings.keep_images_days, now)
            conn = getattr(saver, "conn", None)
            if conn is not None and not dry_run:
                prune_checkpoints(conn)

        heartbeat = Heartbeat(
            None if dry_run else settings.heartbeat_path,
            None if dry_run else settings.metrics_path,
            interval=settings.heartbeat_seconds,
            notifier=SystemdNotifier(settings.notify_socket),
        )
        loop = LiveLoop(
            make_source,
            make_detector,
            pipeline,
            HealthMonitor(calendar, clock),
            LoopConfig(
                daily_read_time=settings.daily_read_time,
                keep_images_days=settings.keep_images_days,
                image_filters=image_filters,
            ),
            ledger=ledger,
            clock=clock,
            sleep=time.sleep,
            status_path=None if dry_run else settings.status_path,
            status=LoopStatus(started_at=now_iso(clock()), calendar=label, dry_run=dry_run),
            maintenance=maintenance,
            on_result=lambda trigger, result: _print_result(trigger.value, result, dry),
            heartbeat=heartbeat,
        )
        typer.echo(f"Watching the board; syncing to {label}. Ctrl+C stops.")
        heartbeat.ready(label)
        try:
            stats = loop.run(max_reads=max_reads)
        except KeyboardInterrupt:
            typer.echo("\nStopped.")
            return
        except FrameSourceError as exc:  # pragma: no cover - the loop handles camera errors
            raise _fail(str(exc)) from exc
        finally:
            heartbeat.stopping()
    typer.echo(f"Done: {stats.frames} frames, {stats.reads} readings.")


# ---------------------------------------------------------------------------- status


def status(env_file: EnvFileOption = Path(".env")) -> None:
    """Show what the sync is doing: health, last reading, Claude spend."""
    import json

    from wbcal.budget import BudgetLedger, Limits
    from wbcal.live import read_status

    settings = load_settings(env_file)
    now = dt.datetime.now(settings.tz)
    current = read_status(settings.status_path)
    if current is None:
        typer.echo("The sync has not run on this machine yet (`wbcal run`).")
    else:
        typer.echo(f"State: {current.state}" + (f" ({current.reason})" if current.reason else ""))
        typer.echo(f"Calendar: {current.calendar}" + ("  [dry run]" if current.dry_run else ""))
        typer.echo(f"Running since: {current.started_at}; last update {current.updated_at}")
        if current.last_read_at:
            typer.echo(
                f"Last reading: {current.last_read_at} ({current.last_read_trigger}): "
                f"{current.last_summary}"
            )
        if current.warning_error:
            typer.echo(f"Couldn't update the warning event: {current.warning_error}")
    ledger = BudgetLedger(
        settings.budget_ledger_path,
        Limits(
            monthly_budget_usd=settings.monthly_budget_usd,
            max_calls_per_day=settings.max_calls_per_day,
        ),
    )
    typer.echo(
        f"Claude: ${ledger.month_spend(now):.2f} of ${settings.monthly_budget_usd:.2f} this month; "
        f"{ledger.calls_today(now)} of {settings.max_calls_per_day} calls today."
    )
    history = settings.history_path
    if history.is_file():
        lines = [ln for ln in history.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            typer.echo("Recent readings:")
        for line in lines[-5:]:
            entry = json.loads(line)
            plan = entry.get("plan") or {}
            changes = (
                f"+{plan.get('creates', 0)} ~{plan.get('updates', 0)} -{plan.get('deletes', 0)}"
                if plan
                else ""
            )
            typer.echo(f"  {entry.get('at')}  {entry.get('outcome'):<9} {changes}  "
                       f"${entry.get('cost_usd', 0):.4f}")  # fmt: skip


# ---------------------------------------------------------------------------- service


def health(
    max_age: Annotated[
        int,
        typer.Option(
            "--max-age",
            min=1,
            help="Seconds without a heartbeat before the sync counts as stuck. A reading that "
            "escalates can take a few minutes, so keep this well above WBCAL_HEARTBEAT_SECONDS.",
        ),
    ] = 900,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Exit 0 if `wbcal run` is alive and not down, 1 otherwise (Docker HEALTHCHECK, scripts)."""
    from wbcal.live.service import heartbeat_age, read_pulse

    settings = load_settings(env_file)
    now = dt.datetime.now(settings.tz)
    age = heartbeat_age(settings.heartbeat_path, now)
    pulse = read_pulse(settings.heartbeat_path)
    if age is None or pulse is None:
        raise _fail(f"unhealthy: no heartbeat at {settings.heartbeat_path} (is `wbcal run` up?)")
    seconds = int(age.total_seconds())
    detail = (
        f"heartbeat {seconds}s ago, {pulse.fps} fps, CPU {pulse.cpu_percent}%, "
        f"{pulse.rss_mb} MB, state {pulse.state}"
    )
    if seconds > max_age:
        raise _fail(f"unhealthy: {detail} (older than {max_age}s)")
    if pulse.state == "down":
        raise _fail(f"unhealthy: {detail}; see `wbcal status`")
    typer.echo(f"healthy: {detail}")


def report(
    days: Annotated[int, typer.Option("--days", min=1, help="How many days, ending today.")] = 7,
    readings: Annotated[
        bool, typer.Option("--readings", help="Also list every reading and what it changed.")
    ] = False,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Per-day numbers from this machine: FPS, CPU, memory, detections, Claude calls and cost."""
    from wbcal.budget import BudgetLedger, Limits
    from wbcal.live.report import daily_stats, format_readings, format_table
    from wbcal.live.service import read_metrics

    settings = load_settings(env_file)
    tz = settings.tz
    last = dt.datetime.now(tz).date()
    first = last - dt.timedelta(days=days - 1)
    metrics = list(read_metrics(settings.metrics_path))
    ledger = BudgetLedger(settings.budget_ledger_path, Limits(settings.monthly_budget_usd))
    if not metrics:
        typer.echo(f"No metrics yet at {settings.metrics_path}; samples are written hourly.")
    typer.echo(format_table(daily_stats(metrics, ledger.entries, tz, first=first, last=last)))
    if readings:
        typer.echo("")
        typer.echo(format_readings(metrics, tz, first))


def capture(
    out: Annotated[
        Path,
        typer.Argument(help="A .jpg/.png for one photo, or a folder when --seconds is given."),
    ],
    source: Annotated[
        str | None,
        typer.Option(
            "--source",
            help="Camera to use; default WBCAL_FRAME_SOURCE (webcam[:N] or picamera[:N]).",
        ),
    ] = None,
    seconds: Annotated[
        float | None,
        typer.Option(
            "--seconds", min=1, help="Record this long into the folder OUT, for `wbcal tune`."
        ),
    ] = None,
    warmup: Annotated[
        int, typer.Option("--warmup", min=0, help="Frames to skip while exposure settles.")
    ] = 3,
    env_file: EnvFileOption = Path(".env"),
) -> None:
    """Take a photo (for `wbcal calibrate`) or a recording (for `wbcal tune`) from the camera."""
    import cv2

    from wbcal.sources import CameraOptions, open_source, source_from_settings
    from wbcal.vision.frames import FrameSourceError

    settings = load_settings(env_file)
    src = (
        open_source(source, camera=CameraOptions.from_settings(settings))
        if source is not None
        else source_from_settings(settings)
    )
    if seconds is not None:
        out.mkdir(parents=True, exist_ok=True)
    written = 0
    try:
        for frame in src.frames():
            if frame.index < warmup:
                continue
            if seconds is None:
                if not cv2.imwrite(str(out), frame.image):
                    raise _fail(f"could not write {out} (use a .jpg or .png name)")
                typer.echo(f"Photo written to {out}. Next: wbcal calibrate {out} --out preview.jpg")
                return
            cv2.imwrite(str(out / f"{written:06d}.jpg"), frame.image)
            written += 1
            if frame.timestamp >= seconds:
                break
    except FrameSourceError as exc:
        raise _fail(str(exc)) from exc
    except KeyboardInterrupt:
        typer.echo("\nStopped early.")
    if seconds is None:
        raise _fail("the camera returned no frames")
    interval = 1.0 / settings.camera_fps
    typer.echo(
        f"Wrote {written} frames to {out}. Next: wbcal tune --source {out} "
        f"--interval {interval:g} --edits <seconds when you finished each edit>"
    )


def _image_filters(settings: Settings) -> ImageFilters:
    """The tuned image filters, announced when any are on (a broken file stops the run)."""
    from wbcal.vision.filters import FilterFileError, load_filters

    try:
        filters = load_filters(settings.image_filters_path)
    except FilterFileError as exc:
        raise _fail(f"{exc}. Re-run `wbcal filters tune` or delete the file.") from exc
    if not filters.is_identity:
        typer.echo(f"Image filters ({settings.image_filters_path}): {filters.describe()}")
    return filters


def register(app: typer.Typer) -> None:
    """Add the setup and live commands to the main ``wbcal`` app."""
    app.add_typer(auth_app, name="auth")
    app.add_typer(calendars_app, name="calendars")
    app.command()(init)
    app.command()(run)
    app.command()(status)
    app.command()(health)
    app.command()(report)
    app.command()(capture)
