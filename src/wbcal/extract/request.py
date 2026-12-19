"""Build the Claude request for one board read (docs/extraction.md, step 2).

The request is laid out so its first part is byte-identical on every call and gets cached: the
system prompt (with its worked example) carries the cache breakpoint. Today's date, the timezone,
the image and any alignment feedback come after it.

Structured outputs: the ``WhiteboardReading`` JSON Schema goes in ``output_config.format``,
transformed by the SDK's own helper exactly as ``client.messages.parse`` does. The extractor then
parses the text with the SDK's ``parse_response`` *after* checking ``stop_reason``.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from functools import cache
from typing import Any

from anthropic.lib._parse._transform import transformed_json_schema
from pydantic import TypeAdapter

from wbcal.config import Effort, ThinkingDisplay
from wbcal.contract import SCHEMA_VERSION, RegionReading, WhiteboardReading
from wbcal.extract.image import BoardImage
from wbcal.prompts import DEFAULT_PROMPT, prompt_digest, system_prompt

MAX_TOKENS = 32_000
"""Room for adaptive thinking plus a large board's JSON. Requests are streamed, so a high cap
does not risk an HTTP timeout; ``stop_reason == "max_tokens"`` is still handled."""


@cache
def output_schema() -> dict[str, Any]:
    """The contract as the JSON Schema structured outputs accepts."""
    return transformed_json_schema(TypeAdapter(WhiteboardReading))


@cache
def schema_digest() -> str:
    text = json.dumps(output_schema(), sort_keys=True)
    return hashlib.sha256(f"{SCHEMA_VERSION}:{text}".encode()).hexdigest()[:12]


@cache
def region_output_schema() -> dict[str, Any]:
    """The :class:`RegionReading` contract as structured outputs accepts it."""
    return transformed_json_schema(TypeAdapter(RegionReading))


@cache
def region_schema_digest() -> str:
    text = json.dumps(region_output_schema(), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class RegionCell:
    """One cell to re-read, with the date the checked grid gives it."""

    row: int
    column: int
    date: dt.date | None

    def describe(self) -> str:
        when = f" ({self.date.strftime('%a')} {self.date.isoformat()})" if self.date else ""
        return f"row {self.row}, column {self.column}{when}"


@dataclass(frozen=True)
class RegionSpec:
    """What a region re-read needs besides the board photo (strategy ``region``).

    ``grid_json`` is the fast reading's layout and date anchors, which passed the alignment
    check; ``crop`` is an enlarged JPEG of the area around ``cells`` (``None`` when the cells
    cover most of the board, so a crop would add nothing).
    """

    grid_json: str
    cells: tuple[RegionCell, ...]
    crop: bytes | None = None
    crop_box: tuple[int, int, int, int] | None = None
    """``(x, y, width, height)`` of the crop in the board image, before enlarging."""

    def key_parts(self) -> dict[str, Any]:
        return {
            "schema": region_schema_digest(),
            "grid": hashlib.sha256(self.grid_json.encode()).hexdigest(),
            "cells": [[c.row, c.column] for c in self.cells],
            "crop": hashlib.sha256(self.crop).hexdigest() if self.crop is not None else "",
        }

    def text(self) -> str:
        """The variable part of the request: the checked grid and the cells to re-read."""
        lines = [
            "The grid of this board was already read and passed the date check:",
            self.grid_json,
            "",
            "Re-read only these cells:",
            *(f"- {c.describe()}" for c in self.cells),
        ]
        if self.crop is not None:
            lines += [
                "",
                "The second image is an enlarged crop around these cells, to help you read "
                "small writing. Its edges are approximate; use the full photo to tell which "
                "cell an item is in.",
            ]
        return "\n".join(lines)


def date_context(today: dt.date, timezone: str) -> str:
    return (
        f"Today is {today.isoformat()} ({today.strftime('%A')}). "
        f"Timezone: {timezone}. Read the whiteboard calendar in this photo."
    )


@dataclass(frozen=True)
class ClaudeRequest:
    """Everything that determines one call. Two equal requests get the same answer key."""

    model: str
    effort: Effort
    image: BoardImage
    today: dt.date
    timezone: str
    prompt_version: str = DEFAULT_PROMPT
    feedback: str | None = None
    """Alignment mismatches from the previous attempt, for the one retry."""
    sample: int = 0
    """Repeat number, so repeated reads of one board (agreement evals) get their own fixture."""
    max_tokens: int = MAX_TOKENS
    thinking_display: ThinkingDisplay = "omitted"
    """``summarized`` asks for a readable summary of the reasoning in the reply's ``thinking``
    blocks (same billing; docs/evals/README.md)."""
    region: RegionSpec | None = None
    """Set for a region re-read (strategy ``region``); ``prompt_version`` is then the region
    prompt and the answer is a :class:`RegionReading`."""

    @property
    def key(self) -> str:
        """Stable identity of the request: the fixture key and the batch ``custom_id``."""
        parts = {
            "model": self.model,
            "effort": self.effort,
            "max_tokens": self.max_tokens,
            "prompt": f"{self.prompt_version}:{prompt_digest(self.prompt_version)}",
            "schema": schema_digest(),
            "image": self.image.sha256,
            "today": self.today.isoformat(),
            "timezone": self.timezone,
            "feedback": self.feedback or "",
            "sample": self.sample,
        }
        if self.region is not None:  # only region reads carry it, so other keys never change
            parts["region"] = self.region.key_parts()
        if self.thinking_display != "omitted":  # same: default keys stay as recorded
            parts["thinking_display"] = self.thinking_display
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def describe(self) -> dict[str, Any]:
        """A secret-free summary stored next to each recorded response."""
        return {
            "model": self.model,
            "effort": self.effort,
            "max_tokens": self.max_tokens,
            "prompt_version": self.prompt_version,
            "prompt_digest": prompt_digest(self.prompt_version),
            "schema_digest": schema_digest(),
            "image_sha256": self.image.sha256,
            "today": self.today.isoformat(),
            "timezone": self.timezone,
            "feedback": self.feedback,
            "sample": self.sample,
            "thinking_display": self.thinking_display,
        } | (
            {}
            if self.region is None
            else {
                "region_cells": [[c.row, c.column] for c in self.region.cells],
                "region_crop_box": self.region.crop_box,
                "region_schema_digest": region_schema_digest(),
            }
        )

    def params(self) -> dict[str, Any]:
        """Keyword arguments for ``client.messages.create`` / ``stream`` / a batch request.

        No ``temperature``/``top_p``/``top_k``/``budget_tokens`` (CLAUDE.md): thinking stays
        adaptive and ``effort`` is the cost lever. ``thinking`` is sent only to ask for a
        summarized display of the reasoning, which does not change what is billed.
        """
        text = date_context(self.today, self.timezone)
        if self.feedback:
            text += (
                "\n\nA previous reading of this same photo failed the date check. Look at the "
                "grid again and fix these problems:\n" + self.feedback
            )
        image_block = _image_block(self.image.data, self.image.media_type)
        content: list[dict[str, Any]] = [image_block]
        schema = output_schema()
        if self.region is not None:
            if self.region.crop is not None:
                content.append(_image_block(self.region.crop, "image/jpeg"))
            text += "\n\n" + self.region.text()
            schema = region_output_schema()
        content.append({"type": "text", "text": text})
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": system_prompt(self.prompt_version),
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": content}],
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        if self.thinking_display != "omitted":
            params["thinking"] = {"type": "adaptive", "display": self.thinking_display}
        return params


def _image_block(data: bytes, media_type: str) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(data).decode("ascii"),
        },
    }
