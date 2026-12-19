"""Typed application settings.

Every setting comes from environment variables or a ``.env`` file (see ``.env.example``).
This is the only module that reads the environment; everything else receives a ``Settings``.
Blank values in ``.env`` mean "use the default", so the example file can be copied as is.
"""

from __future__ import annotations

from datetime import time
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Effort = Literal["low", "medium", "high", "xhigh", "max"]
ThinkingDisplay = Literal["omitted", "summarized"]
"""What a reply's ``thinking`` blocks hold: nothing (the API default) or a readable summary of
the model's reasoning. Billing is the same either way; the raw chain of thought is never
returned."""
Autofocus = Literal["once", "continuous", "off"]
LogFormat = Literal["console", "json"]
BoardCorners = tuple[
    tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]
]


class Sensitivity(StrEnum):
    """Change-detector presets (docs/implementation-plan.md, section 3)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class EscalationStrategy(StrEnum):
    """What the two-tier extractor does when a fast reading needs escalating (spec M2).

    - ``model``: re-read the whole board with the strong model (the original behaviour).
    - ``effort``: re-read the whole board with the fast model at ``WBCAL_EFFORT_ESCALATED``.
    - ``region``: the strong model re-reads only the cells holding tagged items, given the
      fast reading's checked grid; the rest of the fast reading is kept. Falls back to
      ``model`` when the grid itself is in doubt (alignment failed) or a guard asked for it.
    """

    MODEL = "model"
    EFFORT = "effort"
    REGION = "region"


class FrameSourceKind(StrEnum):
    PICAMERA = "picamera"
    WEBCAM = "webcam"
    VIDEO = "video"
    IMAGES = "images"
    SYNTHETIC = "synthetic"


class CalendarBackendKind(StrEnum):
    GOOGLE = "google"
    MEMORY = "memory"


class GoogleScopeMode(StrEnum):
    APP_CREATED = "app_created"
    OWNED = "owned"


class Settings(BaseSettings):
    """All runtime configuration. Names match ``.env.example`` (``WBCAL_`` prefix)."""

    model_config = SettingsConfigDict(
        env_prefix="WBCAL_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    # ---------- Anthropic (Claude API) ----------
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="ANTHROPIC_API_KEY",
        description="Optional; `ant auth login` is preferred.",
    )
    model_fast: str = Field(default="claude-haiku-5-5", min_length=1)
    effort_fast: Effort = "medium"
    model_strong: str = Field(default="claude-opus-5-5", min_length=1)
    effort_strong: Effort = "high"
    escalate_uncertain_ratio: float = Field(default=0.2, ge=0.0, le=1.0)
    escalation_strategy: EscalationStrategy = EscalationStrategy.MODEL
    effort_escalated: Effort = Field(
        default="high",
        description="Effort for the fast model's re-read when WBCAL_ESCALATION_STRATEGY=effort.",
    )
    thinking_display: ThinkingDisplay = Field(
        default="omitted",
        description="'summarized' asks Claude for a readable summary of its reasoning in each "
        "reply (kept in recordings and reading traces). Same cost; changes request keys.",
    )
    monthly_budget_usd: float = Field(default=10.0, ge=0.0)

    # ---------- Google Calendar ----------
    google_client_secrets: Path = Path("./secrets/credentials.json")
    google_token_file: Path = Path("./secrets/token.json")
    google_scope_mode: GoogleScopeMode = GoogleScopeMode.APP_CREATED
    calendar_id: str | None = None
    timezone: str = "America/Phoenix"  # DEFAULT_TIMEZONE

    # ---------- Whiteboard reading ----------
    uncertain_below: float = Field(default=0.7, ge=0.0, le=1.0)
    consensus_reads: int = Field(default=1, ge=1, le=3)
    default_duration_minutes: int = Field(default=60, ge=1, le=24 * 60)
    include_holiday_labels: bool = False
    daily_read_time: time | None = time(12, 0)

    # ---------- Camera / change detection ----------
    frame_source: FrameSourceKind = FrameSourceKind.WEBCAM
    frame_source_arg: str = "0"
    sensitivity: Sensitivity = Sensitivity.MEDIUM
    pixel_threshold: int | None = Field(default=None, ge=0, le=255)
    min_changed_area: float | None = Field(default=None, gt=0.0, le=1.0)
    stable_seconds: float | None = Field(default=None, ge=0.0)
    board_crop: tuple[int, int, int, int] | None = Field(
        default=None, description="Fixed board crop (x, y, w, h) in pixels."
    )
    # NoDecode: read as eight comma-separated numbers, not JSON (see the validator below).
    board_corners: Annotated[BoardCorners | None, NoDecode] = Field(
        default=None,
        description="Hand-picked board corners from `wbcal board select`: top-left, "
        "top-right, bottom-right, bottom-left, each x,y as a fraction (0-1) of the frame. "
        "Blank: find the board automatically. Wins over WBCAL_BOARD_CROP.",
    )
    camera_fps: float = Field(default=2.0, gt=0.0, le=30.0)
    # NoDecode: read as "WIDTHxHEIGHT" text, not JSON (see the validator below).
    camera_size: Annotated[tuple[int, int] | None, NoDecode] = Field(
        default=None,
        description="Capture size, WIDTHxHEIGHT. Blank: 2304x1296 for the Pi camera, "
        "1920x1080 for a webcam.",
    )
    camera_fourcc: str = Field(
        default="MJPG",
        pattern=r"^([A-Za-z0-9 ]{4}|auto)$",
        description="Webcam pixel format; MJPG keeps 1080p fast over USB, auto keeps the "
        "camera's default.",
    )
    camera_autofocus: Autofocus = "once"
    camera_rotate: int = Field(
        default=0, description="Degrees to turn camera frames clockwise: 0, 90, 180 or 270."
    )

    image_filters_file: Path | None = Field(
        default=None,
        description="Tuned image filters (`wbcal filters tune`). Blank: "
        "<state_dir>/image_filters.json. A missing file means no filters.",
    )

    # ---------- Safety and cost limits ----------
    calendar_backend: CalendarBackendKind = CalendarBackendKind.GOOGLE
    confirm_deletes_above: int = Field(default=5, ge=0)
    min_seconds_between_calls: int = Field(default=120, ge=0)
    max_calls_per_day: int = Field(default=50, ge=0)
    keep_images_days: int = Field(default=30, ge=1)
    save_readings: bool = Field(
        default=False,
        description="Save what was sent to Claude and its reading per photo (readings_dir).",
    )
    state_dir: Path = Field(
        default=Path("./data/runtime"),
        description="Local state: the cost ledger, cached readings, held plans (git-ignored).",
    )

    # ---------- Running as a service (Raspberry Pi, Docker) ----------
    log_format: LogFormat = "console"
    heartbeat_seconds: int = Field(default=60, ge=5)
    notify_socket: str | None = Field(
        default=None,
        validation_alias="NOTIFY_SOCKET",
        description="Set by systemd for Type=notify services (readiness and watchdog pings).",
    )

    # ---------- Optional ----------
    langsmith_api_key: SecretStr | None = Field(default=None, validation_alias="LANGSMITH_API_KEY")
    langsmith_tracing: bool = Field(default=False, validation_alias="LANGSMITH_TRACING")
    langsmith_project: str = Field(default="wbcal", validation_alias="LANGSMITH_PROJECT")

    # ---------- Local paths (not in .env.example; rarely changed) ----------
    anthropic_profile_dir: Path = Field(
        default_factory=lambda: Path.home() / ".config" / "anthropic",
        description="Where `ant auth login` stores its profile.",
    )

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            msg = f"unknown IANA timezone {value!r} (example: America/Phoenix)"
            raise ValueError(msg) from exc
        return value

    @field_validator("daily_read_time", mode="before")
    @classmethod
    def _parse_daily_read_time(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            hours, sep, minutes = text.partition(":")
            if not sep or not hours.isdigit() or not minutes.isdigit():
                msg = f"expected HH:MM, got {value!r}"
                raise ValueError(msg)
            return time(int(hours), int(minutes))
        return value

    @field_validator("board_crop", mode="before")
    @classmethod
    def _parse_board_crop(cls, value: object) -> object:
        if isinstance(value, str):
            parts = [p.strip() for p in value.split(",")]
            if len(parts) != 4 or not all(p.isdigit() for p in parts):
                msg = f"expected 'x,y,w,h' as four non-negative integers, got {value!r}"
                raise ValueError(msg)
            x, y, w, h = (int(p) for p in parts)
            if w == 0 or h == 0:
                msg = "board crop width and height must be positive"
                raise ValueError(msg)
            return (x, y, w, h)
        return value

    @field_validator("board_corners", mode="before")
    @classmethod
    def _parse_board_corners(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                numbers = [float(p) for p in value.split(",")]
            except ValueError:
                numbers = []
            if len(numbers) != 8 or not all(0.0 <= n <= 1.0 for n in numbers):
                msg = (
                    "expected eight comma-separated fractions between 0 and 1 "
                    f"(x,y for four corners), got {value!r}; run `wbcal board select`"
                )
                raise ValueError(msg)
            return tuple((numbers[i], numbers[i + 1]) for i in range(0, 8, 2))
        return value

    @field_validator("camera_rotate")
    @classmethod
    def _right_angle(cls, value: int) -> int:
        if value not in (0, 90, 180, 270):
            msg = f"expected 0, 90, 180 or 270 (degrees clockwise), got {value}"
            raise ValueError(msg)
        return value

    @field_validator("camera_size", mode="before")
    @classmethod
    def _parse_camera_size(cls, value: object) -> object:
        if isinstance(value, str):
            width, sep, height = value.lower().replace(" ", "").partition("x")
            if not sep or not width.isdigit() or not height.isdigit():
                msg = f"expected WIDTHxHEIGHT such as 2304x1296, got {value!r}"
                raise ValueError(msg)
            if int(width) == 0 or int(height) == 0:
                msg = "camera width and height must be positive"
                raise ValueError(msg)
            return (int(width), int(height))
        return value

    @property
    def budget_ledger_path(self) -> Path:
        """The JSON-lines ledger of Claude calls and their cost (spec C4)."""
        return self.state_dir / "claude_usage.jsonl"

    @property
    def checkpoint_path(self) -> Path:
        """SQLite checkpoints of the pipeline graph (crash recovery, held plans, S3 state)."""
        return self.state_dir / "pipeline.sqlite"

    @property
    def history_path(self) -> Path:
        """JSON-lines history of every pipeline run."""
        return self.state_dir / "history.jsonl"

    @property
    def status_path(self) -> Path:
        """What the live loop is doing, for ``wbcal status`` (spec O1)."""
        return self.state_dir / "status.json"

    @property
    def heartbeat_path(self) -> Path:
        """Touched every ``heartbeat_seconds`` by the live loop (``wbcal health``, Docker)."""
        return self.state_dir / "heartbeat.json"

    @property
    def metrics_path(self) -> Path:
        """Hourly performance samples and one line per reading, for ``wbcal report``."""
        return self.state_dir / "metrics.jsonl"

    @property
    def images_dir(self) -> Path:
        """Board photos sent to Claude, kept for ``keep_images_days`` (spec O2)."""
        return self.state_dir / "images"

    @property
    def readings_dir(self) -> Path:
        """Reading traces (request and response per photo) when ``save_readings`` is on."""
        return self.state_dir / "readings"

    @property
    def image_filters_path(self) -> Path:
        """Where the tuned image filters live; applied before every Claude read if present."""
        return self.image_filters_file or self.state_dir / "image_filters.json"

    @property
    def tz(self) -> ZoneInfo:
        """The configured timezone as a ``ZoneInfo``."""
        return ZoneInfo(self.timezone)


DEFAULT_TIMEZONE = "America/Phoenix"


def guess_timezone(localtime: Path = Path("/etc/localtime")) -> str:
    """This machine's IANA timezone where it can be told (Linux, macOS), else the default.

    Used only to suggest a value in ``wbcal init``; the setting itself is always explicit.
    """
    try:
        target = str(localtime.resolve())
    except OSError:
        return DEFAULT_TIMEZONE
    _, sep, name = target.partition("zoneinfo/")
    if not sep or not name:
        return DEFAULT_TIMEZONE
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return DEFAULT_TIMEZONE
    return name


def load_settings(env_file: Path | None = Path(".env")) -> Settings:
    """Load settings from the environment and ``env_file`` (``None`` skips the file)."""
    return Settings(_env_file=env_file)
