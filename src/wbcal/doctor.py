"""Environment checks behind ``wbcal doctor``.

Each check returns a ``Check``. ``FAIL`` means the app cannot run as configured; ``WARN`` means
something is missing that a later step (a live run, Google sync) will need, with a hint on how
to fix it. Checks never print secret values, and only ``--online`` calls a network API.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from wbcal.config import CalendarBackendKind, FrameSourceKind, Settings, load_settings

MIN_PYTHON = (3, 12)


class Status(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: Status
    detail: str
    hint: str | None = None


def check_python(version: Sequence[int] | None = None) -> Check:
    if version is None:
        version = tuple(sys.version_info[:3])
    found = ".".join(str(part) for part in version[:3])
    if tuple(version[:2]) >= MIN_PYTHON:
        return Check("python", Status.OK, f"Python {found}")
    need = ".".join(str(part) for part in MIN_PYTHON)
    return Check(
        "python",
        Status.FAIL,
        f"Python {found} is too old; {need}+ is required",
        hint="Run `uv sync`; uv downloads a suitable Python for you.",
    )


def check_env_file(env_file: Path | None) -> Check:
    if env_file is None:
        return Check("env file", Status.OK, "not used (settings from the environment only)")
    if env_file.is_file():
        return Check("env file", Status.OK, f"found {env_file}")
    return Check(
        "env file",
        Status.WARN,
        f"{env_file} not found; using defaults and environment variables",
        hint="Copy .env.example to .env and fill it in.",
    )


def check_anthropic(settings: Settings) -> Check:
    if settings.anthropic_api_key is not None:
        return Check("claude credentials", Status.OK, "ANTHROPIC_API_KEY is set")
    profile_dir = settings.anthropic_profile_dir
    if profile_dir.is_dir() and any(profile_dir.iterdir()):
        return Check("claude credentials", Status.OK, f"`ant auth login` profile in {profile_dir}")
    return Check(
        "claude credentials",
        Status.WARN,
        "no Claude credentials found (needed for live reads)",
        hint="Run `ant auth login`, or set ANTHROPIC_API_KEY. See docs/setup/anthropic.md.",
    )


def _module_installed(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_camera(
    settings: Settings,
    installed: Callable[[str], bool] = _module_installed,
    *,
    platform: str = sys.platform,
    dev: Path = Path("/dev"),
) -> Check | None:
    """Check the configured camera can be found, without opening it.

    Pi camera: picamera2 can be imported. Webcam on Linux: the device exists. Other sources,
    and webcams on Windows and macOS (no device files to look at), are not checked.
    """
    if settings.frame_source is FrameSourceKind.PICAMERA:
        if installed("picamera2"):
            return Check("pi camera", Status.OK, "picamera2 is installed")
        from wbcal.vision.picamera import INSTALL_HINT

        return Check(
            "pi camera",
            Status.FAIL,
            "WBCAL_FRAME_SOURCE=picamera but picamera2 can't be imported",
            hint=INSTALL_HINT,
        )
    if settings.frame_source is FrameSourceKind.WEBCAM and platform.startswith("linux"):
        return _check_webcam_device(settings, dev)
    return None


def _check_webcam_device(settings: Settings, dev: Path) -> Check:
    from wbcal.sources import WEBCAM_SIZE, webcam_device

    device = webcam_device(settings.frame_source_arg)
    path = dev / f"video{device}" if isinstance(device, int) else Path(device)
    size = settings.camera_size or WEBCAM_SIZE
    if path.exists():
        return Check(
            "webcam",
            Status.OK,
            f"{path} found; asking for {size[0]}x{size[1]} {settings.camera_fourcc} "
            "(`wbcal capture` logs the size it gets)",
        )
    found = sorted(str(p) for p in dev.glob("video*"))
    by_id = dev / "v4l" / "by-id"
    stable = sorted(str(p) for p in by_id.iterdir()) if by_id.is_dir() else []
    detail = f"{path} not found; " + (
        f"cameras here: {', '.join(found)}" if found else "no /dev/video* devices at all"
    )
    hint = (
        "Plug the camera in (`v4l2-ctl --list-devices` lists them) and set "
        "WBCAL_FRAME_SOURCE_ARG to its number or path."
    )
    if stable:
        hint += f" A path that survives reboots: {stable[0]}"
    return Check("webcam", Status.WARN, detail, hint=hint)


def check_google(settings: Settings) -> list[Check]:
    if settings.calendar_backend is not CalendarBackendKind.GOOGLE:
        return [
            Check(
                "google calendar",
                Status.WARN,
                f"WBCAL_CALENDAR_BACKEND={settings.calendar_backend.value}: events are kept in "
                "memory on this machine and never reach Google Calendar",
                hint="For a real sync, set WBCAL_CALENDAR_BACKEND=google (or remove the line).",
            )
        ]
    from wbcal.calendar.google_auth import GoogleAuthError, check_client_secrets, missing_scopes

    guide = "See docs/setup/google-calendar.md."
    checks: list[Check] = []
    try:
        check_client_secrets(settings.google_client_secrets)
    except GoogleAuthError as exc:
        checks.append(
            Check(
                "google client secrets",
                Status.WARN,
                str(exc).split(". ", 1)[0],
                hint=f"Download the OAuth client file (Desktop app) from Google Cloud. {guide}",
            )
        )
    else:
        checks.append(
            Check("google client secrets", Status.OK, f"found {settings.google_client_secrets}")
        )
    token = settings.google_token_file
    if not token.is_file():
        checks.append(
            Check(
                "google token",
                Status.WARN,
                f"{token} not found (not signed in yet)",
                hint=f"Sign in with `wbcal auth google`. {guide}",
            )
        )
    elif missing := missing_scopes(token, settings.google_scope_mode):
        names = ", ".join(sorted(s.rsplit("/", 1)[-1] for s in missing))
        checks.append(
            Check(
                "google token",
                Status.WARN,
                f"the saved sign-in lacks {names} "
                f"(WBCAL_GOOGLE_SCOPE_MODE={settings.google_scope_mode.value})",
                hint="Sign in again with `wbcal auth google --force`.",
            )
        )
    else:
        checks.append(Check("google token", Status.OK, f"found {token}"))
    if settings.calendar_id:
        checks.append(Check("target calendar", Status.OK, "WBCAL_CALENDAR_ID is set"))
    else:
        checks.append(
            Check(
                "target calendar",
                Status.WARN,
                "WBCAL_CALENDAR_ID is not set",
                hint='Run `wbcal calendars create "Whiteboard"` (or `calendars use`). ' + guide,
            )
        )
    return checks


def check_google_online(settings: Settings) -> list[Check]:
    """Sign in, open the target calendar and list today's events. Calls the Google API."""
    import datetime as dt

    from wbcal.calendar.base import CalendarError
    from wbcal.calendar.factory import google_service
    from wbcal.calendar.google import GoogleCalendarBackend, GoogleCalendars, close_service

    if settings.calendar_backend is not CalendarBackendKind.GOOGLE or not settings.calendar_id:
        return []
    try:
        service = google_service(settings)
        try:
            info = GoogleCalendars(service).get(settings.calendar_id)
            today = dt.datetime.now(settings.tz).date()
            backend = GoogleCalendarBackend(service, settings.calendar_id, settings.timezone)
            events = backend.list_events(today, today + dt.timedelta(days=7))
        finally:
            close_service(service)
    except CalendarError as exc:
        return [Check("google calendar (online)", Status.FAIL, str(exc))]
    owned = sum(e.owned for e in events)
    detail = (
        f"opened {info.name!r}; {len(events)} events in the next 7 days, {owned} from the board"
    )
    checks = [Check("google calendar (online)", Status.OK, detail)]
    if info.time_zone and info.time_zone != settings.timezone:
        checks.append(
            Check(
                "calendar timezone",
                Status.WARN,
                f"the calendar is in {info.time_zone}, WBCAL_TIMEZONE is {settings.timezone}",
                hint="Events are written in WBCAL_TIMEZONE; set it to where the board hangs.",
            )
        )
    return checks


def _env_name(loc: tuple[int | str, ...]) -> str:
    """Map a validation error location to the environment variable the user sets."""
    if not loc:
        return "settings"
    field = Settings.model_fields.get(str(loc[0]))
    if field is not None and isinstance(field.validation_alias, str):
        return field.validation_alias
    prefix = Settings.model_config.get("env_prefix", "")
    return f"{prefix}{loc[0]}".upper()


def run_checks(env_file: Path | None = Path(".env"), *, online: bool = False) -> list[Check]:
    """Run every check. Settings errors become one ``FAIL`` instead of an exception.

    ``online=True`` adds checks that call the Google API (``wbcal doctor --online``).
    """
    checks = [check_python(), check_env_file(env_file)]
    try:
        settings = load_settings(env_file)
    except ValidationError as exc:
        problems = "; ".join(f"{_env_name(err['loc'])}: {err['msg']}" for err in exc.errors())
        checks.append(
            Check(
                "settings",
                Status.FAIL,
                f"invalid configuration: {problems}",
                hint="Fix the values above in .env (see .env.example for the allowed values).",
            )
        )
        return checks
    checks.append(Check("settings", Status.OK, "configuration is valid"))
    checks.append(check_anthropic(settings))
    camera = check_camera(settings)
    if camera is not None:
        checks.append(camera)
    checks.extend(check_google(settings))
    if online:
        checks.extend(check_google_online(settings))
    return checks


def worst(checks: Sequence[Check]) -> Status:
    """The most severe status in ``checks``."""
    statuses = {c.status for c in checks}
    for status in (Status.FAIL, Status.WARN):
        if status in statuses:
            return status
    return Status.OK
