"""Reading traces: what was sent to Claude for one board photo and what came back.

With ``WBCAL_SAVE_READINGS=true`` (or ``wbcal extract --save DIR``) every extraction writes one
JSON file beside the photos. It holds the request as sent (model, effort, prompt version and
digest, the date context that follows the cached prefix), every call's stop reason, tokens and
cost, the reading the pipeline used, and the fast tier's reading when it was escalated. These
files feed ``wbcal overlay``, ``wbcal extract --show-tiers`` and ``wbcal demo``.

A trace holds board text (event titles) but no credentials. Traces are deleted with the photos
after ``WBCAL_KEEP_IMAGES_DAYS`` (spec O2).
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from wbcal.contract import SCHEMA_VERSION, WhiteboardReading
from wbcal.extract.base import Attempt, Extraction
from wbcal.extract.image import BoardImage
from wbcal.extract.request import MAX_TOKENS, date_context, schema_digest
from wbcal.prompts import prompt_digest
from wbcal.rules import RenderedReading

TRACE_FORMAT = "wbcal.trace/1"
TraceKind = Literal["extract", "escalate"]


@dataclass(frozen=True)
class ReadingTrace:
    """A trace file read back: the final reading and, if escalated, the fast one."""

    path: Path
    data: dict[str, Any]

    @property
    def reading(self) -> WhiteboardReading:
        return WhiteboardReading.model_validate(self.data["response"]["reading"])

    @property
    def fast_reading(self) -> WhiteboardReading | None:
        raw = self.data["response"].get("fast_reading")
        return None if raw is None else WhiteboardReading.model_validate(raw)

    @property
    def region_cells(self) -> list[tuple[int, int]]:
        """Cells a region escalation re-read; empty for any other trace."""
        region = self.data["response"].get("region") or {}
        return [(int(r), int(c)) for r, c in region.get("cells", [])]

    @property
    def region_crop_box(self) -> tuple[int, int, int, int] | None:
        """``(x, y, w, h)`` of the crop sent with a region re-read, in the board image."""
        box = (self.data["response"].get("region") or {}).get("crop_box")
        return None if box is None else (int(box[0]), int(box[1]), int(box[2]), int(box[3]))

    @property
    def image_size(self) -> tuple[int, int]:
        """``(width, height)`` of the image Claude read."""
        return int(self.data["image"]["width"]), int(self.data["image"]["height"])

    @property
    def calls(self) -> list[dict[str, Any]]:
        """Every Claude call of the extraction, with its tier, tokens and cost."""
        return list(self.data["response"]["calls"])

    @property
    def tier(self) -> str:
        return str(self.data["response"]["tier"])

    @property
    def image_sha256(self) -> str:
        return str(self.data["image"]["sha256"])

    @property
    def model(self) -> str:
        return str(self.data["response"]["model"])

    @property
    def cost_usd(self) -> float:
        return float(self.data["response"]["cost_usd"])


def _attempt(attempt: Attempt) -> dict[str, Any]:
    return {
        "tier": attempt.tier.value,
        "model": attempt.model,
        "effort": attempt.effort,
        "with_alignment_feedback": attempt.with_feedback,
        "stop_reason": attempt.stop_reason,
        "input_tokens": attempt.usage.input_tokens,
        "output_tokens": attempt.usage.output_tokens,
        "cache_read_tokens": attempt.usage.cache_read_tokens,
        "cache_write_tokens": attempt.usage.cache_write_tokens,
        "cost_usd": round(attempt.cost_usd, 6),
        "latency_s": round(attempt.latency_s, 2),
        "alignment_ok": attempt.alignment_ok,
        "replayed": attempt.replayed,
        "request_key": attempt.request_key[:12],
    }


def _rendered(rendered: RenderedReading) -> dict[str, Any]:
    return {
        "window": [min(rendered.window).isoformat(), max(rendered.window).isoformat()]
        if rendered.window
        else None,
        "alignment_ok": rendered.alignment.ok,
        "tagged_ratio": round(rendered.tagged_ratio, 3),
        "events": [
            {
                "title": e.fields.title,
                "start": e.fields.start.isoformat(),
                "end": e.fields.end.isoformat(),
                "all_day": e.fields.all_day,
                "tag": e.tag.value,
                "source_index": e.source_index,
                "reasons": list(e.reasons),
            }
            for e in rendered.events
        ],
        "skipped": [
            {"title": s.title, "reason": s.reason.value, "source_index": s.source_index}
            for s in rendered.skipped
        ],
    }


def trace_record(
    extraction: Extraction,
    image: BoardImage,
    today: dt.date,
    *,
    timezone: str,
    run_id: str,
    kind: TraceKind,
    at: dt.datetime,
) -> dict[str, Any]:
    """The JSON-ready trace of one extraction."""
    tiers = sorted({a.tier.value for a in extraction.attempts})
    return {
        "format": TRACE_FORMAT,
        "kind": kind,
        "at": at.isoformat(timespec="seconds"),
        "run_id": run_id,
        "image": {
            "sha256": image.sha256,
            "file": f"{image.sha256}.jpg",
            "width": image.width,
            "height": image.height,
            "cropped": image.cropped,
        },
        "request": {
            "prompt_version": extraction.prompt_version,
            "prompt_digest": prompt_digest(extraction.prompt_version),
            "prompt_file": f"src/wbcal/prompts/{extraction.prompt_version}.md",
            "schema_version": SCHEMA_VERSION,
            "schema_digest": schema_digest(),
            "output_config": "format: WhiteboardReading JSON schema (structured outputs)",
            "max_tokens": MAX_TOKENS,
            "cached_prefix": "system prompt + worked example (byte-stable)",
            "after_cache": [
                {"type": "text", "text": date_context(today, timezone)},
                {"type": "image", "media_type": image.media_type, "sha256": image.sha256},
            ],
            "tiers_called": tiers,
        },
        "response": {
            "tier": extraction.tier.value,
            "model": extraction.model,
            "escalated": extraction.escalated,
            "escalation_reasons": list(extraction.escalation_reasons),
            "escalation_strategy": extraction.escalation_strategy,
            "region": None
            if not extraction.region_cells
            else {
                "cells": [list(c) for c in extraction.region_cells],
                "crop_box": None
                if extraction.region_crop_box is None
                else list(extraction.region_crop_box),
            },
            "cost_usd": round(extraction.cost_usd, 6),
            "calls": [_attempt(a) for a in extraction.attempts],
            "reading": extraction.reading.model_dump(mode="json"),
            "rendered": _rendered(extraction.rendered),
            "fast_reading": None
            if extraction.fast_reading is None
            else extraction.fast_reading.model_dump(mode="json"),
            "fast_rendered": None
            if extraction.fast_rendered is None
            else _rendered(extraction.fast_rendered),
        },
    }


def write_trace(
    folder: Path,
    extraction: Extraction,
    image: BoardImage,
    today: dt.date,
    *,
    timezone: str,
    run_id: str,
    kind: TraceKind,
    at: dt.datetime,
) -> Path:
    """Write the trace as ``<time>_<sha12>_<kind>.json`` in ``folder``; return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    record = trace_record(
        extraction, image, today, timezone=timezone, run_id=run_id, kind=kind, at=at
    )
    stem = f"{at:%Y%m%dT%H%M%S}_{image.sha256[:12]}_{kind}"
    path = folder / f"{stem}.json"
    n = 1
    while path.exists():  # the same photo read twice in one second (e.g. a re-run)
        n += 1
        path = folder / f"{stem}-{n}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def load_trace(path: Path) -> ReadingTrace:
    """Read a trace file. Raises ``ValueError`` if it is not one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != TRACE_FORMAT:
        msg = f"{path} is not a wbcal reading trace"
        raise ValueError(msg)
    return ReadingTrace(path, data)


def load_reading(path: Path) -> tuple[WhiteboardReading, WhiteboardReading | None]:
    """A reading and the fast reading (if any) from a trace or a plain ``extract --json`` file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and data.get("format") == TRACE_FORMAT:
        trace = ReadingTrace(path, data)
        return trace.reading, trace.fast_reading
    return WhiteboardReading.model_validate(data), None
