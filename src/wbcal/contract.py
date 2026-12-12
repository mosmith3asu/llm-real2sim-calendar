"""The ``WhiteboardReading`` contract: what Claude returns for one board photo.

This is the boundary between the model and the rest of the app (CLAUDE.md, architecture rule 2).
Everything downstream of the extractor consumes these models, never raw model text. The field
order is deliberate: the model fills in the layout first, then the date anchors, then the events,
so it has to work out the grid before it reads anything (docs/extraction.md, section 3).

Every ``description`` below is part of the schema the model sees, so treat it as prompt text.
Changing a field means bumping ``schema_version`` and updating the fixtures.

Rows and columns are 1-based and counted from the top-left cell of the grid.

The models are deliberately permissive about cross-field consistency (for example an
``end_date`` before ``start_date``): one odd item must not throw away a whole reading. Those
cases are handled item by item in :mod:`wbcal.rules`.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION: Literal["1.0"] = "1.0"


class Legibility(StrEnum):
    """How well an item could be read."""

    CLEAR = "clear"
    UNCERTAIN = "uncertain"
    UNREADABLE = "unreadable"


class Weekday(StrEnum):
    """A day of the week, as a board column represents it."""

    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"

    @property
    def iso_index(self) -> int:
        """Index matching ``datetime.date.weekday()`` (Monday is 0)."""
        return list(Weekday).index(self)

    @classmethod
    def of(cls, day: dt.date) -> Weekday:
        """The weekday of ``day``."""
        return list(cls)[day.weekday()]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CellRef(_Model):
    """One cell of the board grid."""

    row: int = Field(ge=1, description="Row of the cell, 1 = top row of the grid.")
    column: int = Field(ge=1, description="Column of the cell, 1 = leftmost column.")


class GridLayout(_Model):
    """The board's grid, described before any date or event is read."""

    description: str = Field(
        description=(
            "One sentence describing the layout, e.g. 'Sunday-first monthly grid, Nov-Dec, "
            "rolling into Jan'."
        )
    )
    columns: int = Field(ge=1, description="Number of day columns in the grid.")
    rows: int = Field(ge=1, description="Number of week rows in the grid.")
    column_weekdays: list[Weekday] = Field(
        description=(
            "The weekday each column represents, left to right, one entry per column. "
            "Use the column headers if there are any; otherwise infer them from the dates."
        )
    )
    month_labels: list[str] = Field(
        default_factory=list,
        description=(
            "Month labels written on the board and where they apply, e.g. 'NOVEMBER rows 1-5'."
        ),
    )


class DateAnchor(_Model):
    """A cell with a day number written in it, resolved to a real date."""

    row: int = Field(ge=1, description="Row of the cell, 1 = top row.")
    column: int = Field(ge=1, description="Column of the cell, 1 = leftmost column.")
    day_number: int = Field(ge=1, le=31, description="The day number written in the cell.")
    date: dt.date = Field(
        description=(
            "The resolved calendar date (YYYY-MM-DD). Choose the month from the month labels "
            "and the number sequence (a 1 after 30 or 31 starts a new month), and the year that "
            "puts the board's range closest to today. Days after December roll into next year."
        )
    )


class BoardEvent(_Model):
    """One item on the board that represents an event."""

    title: str = Field(
        description=(
            "The event name as best read, with obvious misspellings fixed. Empty if the item "
            "is unreadable. Do not add any tags or markers to the title."
        )
    )
    raw_text: str = Field(description="The characters exactly as written on the board.")
    start_date: dt.date = Field(description="Date of the first cell the item belongs to.")
    end_date: dt.date = Field(
        description=(
            "Date of the last cell the item covers. Equal to start_date unless a bar or arrow "
            "carries it across several days."
        )
    )
    start_time_text: str | None = Field(
        default=None,
        description="Start time exactly as written (e.g. '1:30', '7:00PM'), or null if none.",
    )
    end_time_text: str | None = Field(
        default=None, description="End time exactly as written, or null if none."
    )
    am_pm_written: bool = Field(
        default=False, description="True if AM or PM is written next to the time."
    )
    legibility: Legibility = Field(
        description=(
            "'clear' if you can read it confidently, 'uncertain' if you are guessing at part "
            "of it, 'unreadable' if you can see an item but cannot read its text."
        )
    )
    confidence: float = Field(
        ge=0.0, le=1.0, description="Your confidence in this item's title and date, 0 to 1."
    )
    crossed_out: bool = Field(default=False, description="True if the item is struck through.")
    is_holiday_label: bool = Field(
        default=False,
        description="True for pre-printed or decal holiday text (e.g. 'Veteran's Day').",
    )
    color: str = Field(
        description=(
            "Marker or sticky-note colour. Text in different colours is always reported as "
            "separate items, even in the same cell."
        )
    )
    medium: str = Field(
        description="What it is written with, e.g. 'green marker', 'orange sticky note'."
    )
    location_on_board: str = Field(
        description="Short note on where it is, e.g. 'row 3, Wednesday cell, boxed in navy'."
    )
    anchors: list[CellRef] = Field(
        default_factory=list, description="The grid cells this item occupies."
    )


class WhiteboardReading(_Model):
    """Everything read from one board photo. Fill the fields in order."""

    schema_version: Literal["1.0"] = Field(
        default=SCHEMA_VERSION, description="Contract version; always '1.0'."
    )
    layout: GridLayout = Field(description="Step 1: the grid layout.")
    anchors: list[DateAnchor] = Field(
        description="Step 2: every cell with a written day number, resolved to a date."
    )
    events: list[BoardEvent] = Field(
        description="Step 3: every item that represents an event, one per marker colour."
    )
    non_event_marks: list[str] = Field(
        default_factory=list,
        description="Doodles, decorations and stray marks that are not events.",
    )


class RegionReading(_Model):
    """A re-read of a few cells of a board whose grid was already read and checked.

    Used only by region escalation (``WBCAL_ESCALATION_STRATEGY=region``): the strong model
    reports the events in the listed cells, and code puts them in place of the fast reading's
    events there. The result is still a :class:`WhiteboardReading`, so nothing downstream
    changes and ``WhiteboardReading``'s schema (and ``SCHEMA_VERSION``) is untouched.
    """

    events: list[BoardEvent] = Field(
        description=(
            "Every item that touches at least one of the listed cells, one per marker colour. "
            "Use the dates of the checked grid you were given."
        )
    )
    non_event_marks: list[str] = Field(
        default_factory=list,
        description="Doodles, decorations and stray marks in the listed cells.",
    )
