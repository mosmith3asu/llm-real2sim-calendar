"""``wbcal run --dry-run``: a calendar that reads the real one and only pretends to write.

Writes are recorded (and shown to the user) instead of being sent. Within one process the
pretend writes are visible to later reads, so a second reading plans against what the first one
would have written, like a real run.
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Mapping
from dataclasses import dataclass

from wbcal.calendar.base import CalendarBackend, CalendarEvent, EventFields, EventNotFoundError


@dataclass(frozen=True)
class PlannedWrite:
    action: str
    """``create``, ``update`` or ``delete``."""
    fields: EventFields

    def describe(self) -> str:
        return f"{self.action:<6}  {describe_when(self.fields)}  {self.fields.title}"


def describe_when(fields: EventFields) -> str:
    """``2026-12-25 (all day)``, ``2026-12-25 to 2026-12-27 (all day)`` or
    ``2026-11-06 19:00-20:00`` (the end shown, so a dry run shows how long each event is)."""
    if fields.all_day:
        last = fields.end - dt.timedelta(days=1)  # all-day ends are exclusive
        if last > fields.start:
            return f"{fields.start} to {last} (all day)"
        return f"{fields.start} (all day)"
    start = fields.start.strftime("%Y-%m-%d %H:%M")
    if fields.end.strftime("%Y-%m-%d") == fields.start.strftime("%Y-%m-%d"):
        return f"{start}-{fields.end:%H:%M}"
    return f"{start} to {fields.end:%Y-%m-%d %H:%M}"


class DryRunCalendar:
    """Wraps a backend: reads go through, writes are recorded in :attr:`writes`."""

    def __init__(self, backend: CalendarBackend) -> None:
        self.backend = backend
        self.writes: list[PlannedWrite] = []
        self._ids = itertools.count(1)
        self._created: dict[str, CalendarEvent] = {}
        self._changed: dict[str, CalendarEvent] = {}
        self._deleted: set[str] = set()

    def take_writes(self) -> list[PlannedWrite]:
        """The writes recorded since the last call."""
        writes, self.writes = self.writes, []
        return writes

    def list_events(self, start: dt.date, end: dt.date) -> list[CalendarEvent]:
        events = [
            self._changed.get(e.id, e)
            for e in self.backend.list_events(start, end)
            if e.id not in self._deleted
        ]
        events = [e for e in events if e.fields.overlaps(start, end)]
        return events + [e for e in self._created.values() if e.fields.overlaps(start, end)]

    def get_event(self, event_id: str) -> CalendarEvent:
        if event_id in self._deleted:
            raise EventNotFoundError(event_id)
        if event_id in self._created:
            return self._created[event_id]
        if event_id in self._changed:
            return self._changed[event_id]
        return self.backend.get_event(event_id)

    def create_event(self, fields: EventFields, private: Mapping[str, str]) -> CalendarEvent:
        event = CalendarEvent(id=f"dry-run-{next(self._ids)}", fields=fields, private=private)
        self._created[event.id] = event
        self.writes.append(PlannedWrite("create", fields))
        return event

    def update_event(
        self, event_id: str, fields: EventFields, private: Mapping[str, str]
    ) -> CalendarEvent:
        self.get_event(event_id)
        event = CalendarEvent(id=event_id, fields=fields, private=private)
        if event_id in self._created:
            self._created[event_id] = event
        else:
            self._changed[event_id] = event
        self.writes.append(PlannedWrite("update", fields))
        return event

    def delete_event(self, event_id: str) -> None:
        event = self.get_event(event_id)
        if self._created.pop(event_id, None) is None:
            self._deleted.add(event_id)
        self.writes.append(PlannedWrite("delete", event.fields))


class RecordingCalendar:
    """Wraps a backend: every call goes through, and successful writes are recorded too.

    ``wbcal run --once`` uses it to list what it wrote, the same way a dry run lists what it
    would write, so a user can find the new events in Google Calendar.
    """

    def __init__(self, backend: CalendarBackend) -> None:
        self.backend = backend
        self.writes: list[PlannedWrite] = []

    def take_writes(self) -> list[PlannedWrite]:
        """The writes made since the last call."""
        writes, self.writes = self.writes, []
        return writes

    def list_events(self, start: dt.date, end: dt.date) -> list[CalendarEvent]:
        return self.backend.list_events(start, end)

    def get_event(self, event_id: str) -> CalendarEvent:
        return self.backend.get_event(event_id)

    def create_event(self, fields: EventFields, private: Mapping[str, str]) -> CalendarEvent:
        event = self.backend.create_event(fields, private)
        self.writes.append(PlannedWrite("create", event.fields))
        return event

    def update_event(
        self, event_id: str, fields: EventFields, private: Mapping[str, str]
    ) -> CalendarEvent:
        event = self.backend.update_event(event_id, fields, private)
        self.writes.append(PlannedWrite("update", event.fields))
        return event

    def delete_event(self, event_id: str) -> None:
        event = self.backend.get_event(event_id)
        self.backend.delete_event(event_id)
        self.writes.append(PlannedWrite("delete", event.fields))
