"""Fakes for the extractor (CLAUDE.md rule 3: every integration ships with its fake).

- :class:`GroundTruthExtractor` returns a known reading, so pipeline tests do not depend on
  model accuracy.
- :class:`ScriptedTransport` answers Claude requests with canned ``Message`` objects, so the
  real :class:`~wbcal.extract.claude.ClaudeExtractor` logic (stop reasons, retries, escalation,
  cost) runs offline. :func:`fake_message` builds those messages.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping
from typing import Literal

from anthropic.types import Message, TextBlock, Usage

from wbcal.contract import WhiteboardReading
from wbcal.extract.base import Extraction, Tier
from wbcal.extract.image import BoardImage
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.transport import TransportResult
from wbcal.prompts import DEFAULT_PROMPT
from wbcal.rules import ReadContext, RuleConfig, render_reading

StopReason = Literal["end_turn", "max_tokens", "refusal", "schema_enforcement_failed"]


def fake_message(
    reading: WhiteboardReading | str,
    *,
    model: str = "claude-haiku-5-5",
    stop_reason: StopReason = "end_turn",
    input_tokens: int = 4_000,
    output_tokens: int = 3_000,
    cache_read_tokens: int = 0,
) -> Message:
    """A ``Message`` as the API would return it for ``reading`` (or for raw ``text``)."""
    text = reading if isinstance(reading, str) else reading.model_dump_json()
    message = Message(
        id="msg_fake",
        type="message",
        role="assistant",
        model=model,
        content=[TextBlock(type="text", text=text)],
        stop_reason="end_turn",
        stop_sequence=None,
        usage=Usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_input_tokens=cache_read_tokens,
            cache_creation_input_tokens=0,
        ),
    )
    # model_copy doesn't validate: schema_enforcement_failed is newer than the pinned SDK.
    return message.model_copy(update={"stop_reason": stop_reason})


Responder = Callable[[ClaudeRequest], Message]


class ScriptedTransport:
    """Answers each request with ``responder(request)`` and remembers every request it saw."""

    def __init__(self, responder: Responder | Mapping[str, Message]) -> None:
        if isinstance(responder, Mapping):
            table = dict(responder)

            def by_model(request: ClaudeRequest) -> Message:
                return table[request.model]

            self.responder: Responder = by_model
        else:
            self.responder = responder
        self.requests: list[ClaudeRequest] = []

    def send(self, request: ClaudeRequest) -> TransportResult:
        self.requests.append(request)
        return TransportResult(message=self.responder(request), latency_s=0.5)


class GroundTruthExtractor:
    """Returns ``truth`` for every image, with no Claude call."""

    def __init__(self, truth: WhiteboardReading, rules: RuleConfig) -> None:
        self.truth = truth
        self.rules = rules

    def extract(self, image: BoardImage, today: dt.date) -> Extraction:
        rendered = render_reading(
            self.truth, self.rules, ReadContext(model="ground-truth", run_id=""), None
        )
        return Extraction(
            reading=self.truth,
            rendered=rendered,
            tier=Tier.FAST,
            model="ground-truth",
            prompt_version=DEFAULT_PROMPT,
            image_sha256=image.sha256,
        )
