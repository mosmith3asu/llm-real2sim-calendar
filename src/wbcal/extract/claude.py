"""The two-tier Claude extractor (spec M1-M3, docs/extraction.md).

1. Read with the fast tier (Haiku 5.5).
2. Check ``stop_reason`` (refusal, max_tokens) before touching the parsed output.
3. Run the date-alignment check. On failure, re-ask the same tier once with the mismatches.
4. Escalate if the alignment still fails, if more than ``WBCAL_ESCALATE_UNCERTAIN_RATIO`` of
   the events would be tagged ``[?]``/``[!]``, or if the caller's guard check says the plan
   would trip the mass-delete guard. How depends on ``WBCAL_ESCALATION_STRATEGY``
   (docs/escalation.md): ``model`` re-reads the whole board with the strong tier (Opus 5.5)
   and uses that reading in full; ``effort`` re-reads it with the fast model at a higher
   effort; ``region`` has the strong tier re-read only the cells holding tagged items and
   merges them into the fast reading (whole-board ``model`` when the grid itself is in doubt).

Every call is charged to the budget ledger from its ``usage`` (spec C4) and logged with its token
counts and cost. Replayed fixtures cost nothing and are not charged.
"""

from __future__ import annotations

import datetime as dt
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

from anthropic.lib._parse._response import parse_response
from anthropic.types import Message
from pydantic import ValidationError

from wbcal.alignment import AlignmentReport, check_alignment
from wbcal.budget import BudgetLedger, LedgerEntry, Purpose, TokenUsage, cost_of
from wbcal.config import Effort, EscalationStrategy, Settings, ThinkingDisplay
from wbcal.contract import RegionReading, WhiteboardReading
from wbcal.extract.base import (
    Attempt,
    Extraction,
    ExtractionError,
    InvalidOutputError,
    RefusalError,
    Tier,
    TierMode,
    TruncatedError,
)
from wbcal.extract.image import BoardImage
from wbcal.extract.region import REGION_PROMPT, disputed_cells, merge_region, region_spec
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.trace import TraceKind, write_trace
from wbcal.extract.transport import Transport
from wbcal.log import current_run_id, get_logger
from wbcal.prompts import DEFAULT_PROMPT, prompt_digest
from wbcal.rules import ReadContext, RenderedReading, RuleConfig, render_reading

log = get_logger(__name__)

EscalationCheck = Callable[[RenderedReading], str | None]
"""Returns a reason to escalate (e.g. the plan trips the mass-delete guard), or ``None``."""

ESTIMATE_USAGE = TokenUsage(input_tokens=5_000, output_tokens=8_000)
"""Rough size of one read, used only to refuse a call that would cross the budget."""


@dataclass(frozen=True)
class TierSettings:
    model: str
    effort: Effort


@dataclass(frozen=True)
class ExtractorConfig:
    fast: TierSettings
    strong: TierSettings
    escalate_uncertain_ratio: float = 0.2
    prompt_version: str = DEFAULT_PROMPT
    timezone: str = "America/Phoenix"
    escalation: EscalationStrategy = EscalationStrategy.MODEL
    escalated_effort: Effort = "high"
    """Effort of the fast model's re-read under the ``effort`` strategy."""
    region_prompt_version: str = REGION_PROMPT
    thinking_display: ThinkingDisplay = "omitted"

    @classmethod
    def from_settings(cls, settings: Settings) -> ExtractorConfig:
        return cls(
            fast=TierSettings(settings.model_fast, settings.effort_fast),
            strong=TierSettings(settings.model_strong, settings.effort_strong),
            escalate_uncertain_ratio=settings.escalate_uncertain_ratio,
            timezone=settings.timezone,
            escalation=settings.escalation_strategy,
            escalated_effort=settings.effort_escalated,
            thinking_display=settings.thinking_display,
        )

    def tier(self, tier: Tier) -> TierSettings:
        if tier is Tier.FAST:
            return self.fast
        if tier is Tier.BOOSTED:
            return TierSettings(self.fast.model, self.escalated_effort)
        return self.strong  # STRONG, and REGION (the strong model re-reads the cells)


@dataclass(frozen=True)
class _TierRead:
    reading: WhiteboardReading
    rendered: RenderedReading
    attempts: tuple[Attempt, ...]
    region_cells: tuple[tuple[int, int], ...] = ()
    region_crop_box: tuple[int, int, int, int] | None = None


class ClaudeExtractor:
    """Reads a board with Claude through a :class:`Transport` (live, recording or replay)."""

    def __init__(
        self,
        transport: Transport,
        config: ExtractorConfig,
        rules: RuleConfig,
        *,
        ledger: BudgetLedger | None = None,
        purpose: Purpose = Purpose.LIVE,
        mode: TierMode = TierMode.TIERED,
        run_id: str = "",
        escalation_check: EscalationCheck | None = None,
        sample: int = 0,
        cache_size: int = 8,
        clock: Callable[[], dt.datetime] | None = None,
        trace_dir: Path | None = None,
    ) -> None:
        self.transport = transport
        self.config = config
        self.rules = rules
        self.ledger = ledger
        self.purpose = purpose
        self.mode = mode
        self.run_id = run_id
        self.escalation_check = escalation_check
        self.sample = sample
        self._cache: OrderedDict[tuple[str, dt.date], Extraction] = OrderedDict()
        self._cache_size = cache_size
        self._clock = clock or (lambda: dt.datetime.now(rules.tz))
        self.trace_dir = trace_dir
        """When set, each extraction writes a reading trace here (``wbcal.extract.trace``)."""
        self.last_trace: Path | None = None

    # ------------------------------------------------------------------ public

    def extract(self, image: BoardImage, today: dt.date) -> Extraction:
        cache_key = (image.sha256, today)
        cached = self._cache.get(cache_key)
        if cached is not None:
            log.info("reading_cache_hit", image=image.sha256[:12])
            return replace(cached, attempts=(), from_cache=True)

        first = Tier.STRONG if self.mode is TierMode.STRONG_ONLY else Tier.FAST
        read = self._read_tier(first, image, today)
        reasons: tuple[str, ...] = ()
        fast_rendered: RenderedReading | None = None
        fast_reading: WhiteboardReading | None = None
        strategy: EscalationStrategy | None = None
        guard_asked = False
        if self.mode.is_tiered:
            reasons, guard_asked = self._escalation_reasons(read.rendered)
        if reasons:
            strategy, why_not = self._pick_strategy(read, guard_asked=guard_asked)
            if why_not:
                reasons += (why_not,)
            log.info(
                "escalating", reasons=list(reasons), strategy=strategy, image=image.sha256[:12]
            )
            try:
                tier, escalated = self._escalated_read(strategy, read, image, today)
            except ExtractionError as exc:
                log.warning("escalation_failed_keeping_fast_reading", error=str(exc))
                read = replace(read, attempts=read.attempts + exc.attempts)
            else:
                fast_rendered = read.rendered
                fast_reading = read.reading
                read = replace(escalated, attempts=read.attempts + escalated.attempts)
                first = tier

        extraction = Extraction(
            reading=read.reading,
            rendered=read.rendered,
            tier=first,
            model=self.config.tier(first).model,
            prompt_version=self.config.prompt_version,
            image_sha256=image.sha256,
            attempts=read.attempts,
            escalation_reasons=reasons,
            escalation_strategy=strategy if reasons else None,
            fast_rendered=fast_rendered,
            fast_reading=fast_reading,
            region_cells=read.region_cells,
            region_crop_box=read.region_crop_box,
        )
        log.info(
            "extraction_done",
            tier=extraction.tier.value,
            strategy=extraction.escalation_strategy,
            model=extraction.model,
            prompt=f"{self.config.prompt_version}:{prompt_digest(self.config.prompt_version)}",
            events=len(extraction.rendered.events),
            tagged_ratio=round(extraction.rendered.tagged_ratio, 3),
            alignment_ok=extraction.alignment.ok,
            escalated=extraction.escalated,
            calls=len(extraction.attempts),
            cost_usd=round(extraction.cost_usd, 6),
        )
        self._trace(extraction, image, today, "extract")
        self._cache[cache_key] = extraction
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return extraction

    def escalate(self, image: BoardImage, today: dt.date, reason: str) -> Extraction:
        """Re-read ``image`` with the strong tier for a reason found after extraction.

        The pipeline calls this when the fast reading's plan would trip the mass-delete guard
        (spec M2), which only the calendar can tell. The strong reading replaces the cached one.
        This is always a whole-board strong read, whatever ``WBCAL_ESCALATION_STRATEGY`` says:
        a held mass delete is about items that went missing, which a re-read of tagged cells
        or a second fast read cannot settle.
        """
        log.info("escalating", reasons=[reason], image=image.sha256[:12])
        read = self._read_tier(Tier.STRONG, image, today)
        extraction = Extraction(
            reading=read.reading,
            rendered=read.rendered,
            tier=Tier.STRONG,
            model=self.config.strong.model,
            prompt_version=self.config.prompt_version,
            image_sha256=image.sha256,
            attempts=read.attempts,
            escalation_reasons=(reason,),
            escalation_strategy=EscalationStrategy.MODEL,
        )
        self._trace(extraction, image, today, "escalate")
        self._cache[(image.sha256, today)] = extraction
        return extraction

    def _trace(
        self, extraction: Extraction, image: BoardImage, today: dt.date, kind: TraceKind
    ) -> None:
        if self.trace_dir is None:
            return
        try:
            self.last_trace = write_trace(
                self.trace_dir,
                extraction,
                image,
                today,
                timezone=self.config.timezone,
                run_id=self.run_id or current_run_id(),
                kind=kind,
                at=self._clock(),
            )
        except OSError as exc:  # a full disk must not lose the reading itself
            log.warning("reading_trace_not_written", error=str(exc))

    # ------------------------------------------------------------------ steps

    def _escalation_reasons(self, rendered: RenderedReading) -> tuple[tuple[str, ...], bool]:
        """Why to escalate (empty: don't), and whether the caller's guard check asked for it."""
        reasons: list[str] = []
        guard_asked = False
        if not rendered.alignment.ok:
            reasons.append("date-alignment check failed after one retry")
        ratio = rendered.tagged_ratio
        if ratio > self.config.escalate_uncertain_ratio:
            reasons.append(
                f"{ratio:.0%} of events tagged [?] or [!] "
                f"(threshold {self.config.escalate_uncertain_ratio:.0%})"
            )
        if self.escalation_check is not None:
            extra = self.escalation_check(rendered)
            if extra:
                reasons.append(extra)
                guard_asked = True
        return tuple(reasons), guard_asked

    def _pick_strategy(
        self, read: _TierRead, *, guard_asked: bool
    ) -> tuple[EscalationStrategy, str | None]:
        """The strategy to escalate with, and why it differs from the requested one, if it does.

        Region re-reads trust the fast reading's grid, so they need the date check to have
        passed and something tagged to re-read; a guard's reason (only the calendar knows it)
        is not about tagged cells either. Otherwise the whole board goes to the strong tier.
        """
        strategy = self.mode.strategy(self.config.escalation)
        if strategy is not EscalationStrategy.REGION:
            return strategy, None
        if not read.rendered.alignment.ok:
            why = "date check failed"
        elif not disputed_cells(read.reading, read.rendered):
            why = "no tagged cells to re-read"
        elif guard_asked:
            why = "a guard asked for a full re-read"
        else:
            return strategy, None
        return EscalationStrategy.MODEL, f"region re-read not possible ({why}): whole board"

    def _escalated_read(
        self, strategy: EscalationStrategy, fast: _TierRead, image: BoardImage, today: dt.date
    ) -> tuple[Tier, _TierRead]:
        if strategy is EscalationStrategy.EFFORT:
            return Tier.BOOSTED, self._read_tier(Tier.BOOSTED, image, today)
        if strategy is EscalationStrategy.REGION:
            return Tier.REGION, self._read_region(fast, image, today)
        return Tier.STRONG, self._read_tier(Tier.STRONG, image, today)

    def _read_region(self, fast: _TierRead, image: BoardImage, today: dt.date) -> _TierRead:
        """The strong tier re-reads the tagged cells; code merges them into the fast reading."""
        cells = disputed_cells(fast.reading, fast.rendered)
        spec = region_spec(image, fast.reading, cells)
        settings = self.config.tier(Tier.REGION)
        request = ClaudeRequest(
            model=settings.model,
            effort=settings.effort,
            image=image,
            today=today,
            timezone=self.config.timezone,
            prompt_version=self.config.region_prompt_version,
            sample=self.sample,
            thinking_display=self.config.thinking_display,
            region=spec,
        )
        region, attempt = self._send(Tier.REGION, request, RegionReading)
        merged, dropped = merge_region(fast.reading, cells, region)
        alignment = check_alignment(merged)
        log.info(
            "region_reread",
            cells=len(cells),
            crop=spec.crop_box,
            fast_events=len(fast.reading.events),
            region_events=len(region.events),
            dropped_outside_cells=dropped,
        )
        rendered = render_reading(
            merged,
            self.rules,
            ReadContext(
                model=f"{self.config.fast.model} + {settings.model} (region re-read)",
                run_id=self.run_id,
            ),
            alignment,
        )
        attempt = replace(attempt, alignment_ok=alignment.ok)
        return _TierRead(
            reading=merged,
            rendered=rendered,
            attempts=(attempt,),
            region_cells=tuple((c.row, c.column) for c in cells),
            region_crop_box=spec.crop_box,
        )

    def _read_tier(self, tier: Tier, image: BoardImage, today: dt.date) -> _TierRead:
        """One read on ``tier``, with the single feedback retry on an alignment failure."""
        reading, alignment, attempt = self._call(tier, image, today, feedback=None)
        attempts: tuple[Attempt, ...] = (attempt,)
        if not alignment.ok:
            log.info("alignment_retry", tier=tier.value, mismatches=len(alignment.mismatches))
            try:
                retry_reading, retry_alignment, retry = self._call(
                    tier, image, today, feedback=alignment.feedback()
                )
            except ExtractionError as exc:
                log.warning("alignment_retry_failed", error=str(exc))
                attempts += exc.attempts
            else:
                attempts += (retry,)
                reading, alignment = retry_reading, retry_alignment
        rendered = render_reading(
            reading,
            self.rules,
            ReadContext(model=self.config.tier(tier).model, run_id=self.run_id),
            alignment,
        )
        return _TierRead(reading=reading, rendered=rendered, attempts=attempts)

    def _call(
        self, tier: Tier, image: BoardImage, today: dt.date, *, feedback: str | None
    ) -> tuple[WhiteboardReading, AlignmentReport, Attempt]:
        settings = self.config.tier(tier)
        request = ClaudeRequest(
            model=settings.model,
            effort=settings.effort,
            image=image,
            today=today,
            timezone=self.config.timezone,
            prompt_version=self.config.prompt_version,
            feedback=feedback,
            sample=self.sample,
            thinking_display=self.config.thinking_display,
        )
        reading, attempt = self._send(tier, request, WhiteboardReading)
        alignment = check_alignment(reading)
        return reading, alignment, replace(attempt, alignment_ok=alignment.ok)

    def _send[Out: (WhiteboardReading, RegionReading)](
        self, tier: Tier, request: ClaudeRequest, output: type[Out]
    ) -> tuple[Out, Attempt]:
        """Send one request (budget check, ledger, log) and parse its answer as ``output``."""
        settings = TierSettings(request.model, request.effort)
        if self.ledger is not None:
            # Budget only: pacing (C3) is per reading and is checked by the live loop, so the
            # re-ask and the escalation inside one reading are not blocked by the call gap.
            self.ledger.check(
                self._clock(),
                self.purpose,
                estimate_usd=cost_of(ESTIMATE_USAGE, settings.model),
                pacing=False,
            )
        result = self.transport.send(request)
        message = result.message
        usage = TokenUsage.of(message.usage)
        cost = 0.0 if result.replayed else cost_of(usage, settings.model, batch=result.batch)
        if self.ledger is not None and not result.replayed:
            self.ledger.record(
                LedgerEntry(
                    at=self._clock(),
                    model=settings.model,
                    purpose=self.purpose,
                    cost_usd=cost,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    run_id=self.run_id,
                )
            )
        attempt = Attempt(
            tier=tier,
            model=settings.model,
            effort=settings.effort,
            request_key=request.key,
            stop_reason=message.stop_reason,
            usage=usage,
            cost_usd=cost,
            latency_s=result.latency_s,
            replayed=result.replayed,
            batch=result.batch,
            with_feedback=request.feedback is not None,
        )
        log.info(
            "claude_call",
            tier=tier.value,
            model=settings.model,
            effort=settings.effort,
            stop_reason=message.stop_reason,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            cost_usd=round(cost, 6),
            latency_s=round(result.latency_s, 2),
            replayed=result.replayed,
            request=request.key[:12],
        )
        return parse_output(message, output, attempt), attempt


def parse_reading(message: Message, attempt: Attempt | None = None) -> WhiteboardReading:
    """Check ``stop_reason`` first, then parse the text with the SDK's structured-output parser."""
    return parse_output(message, WhiteboardReading, attempt)


def parse_output[Out: (WhiteboardReading, RegionReading)](
    message: Message, output: type[Out], attempt: Attempt | None = None
) -> Out:
    """:func:`parse_reading` for any contract model (``WhiteboardReading`` or ``RegionReading``)."""
    attempts = (attempt,) if attempt is not None else ()
    if message.stop_reason == "refusal":
        category = message.stop_details.category if message.stop_details else None
        raise RefusalError(f"Claude declined to read the board (category: {category})", attempts)
    if message.stop_reason == "max_tokens":
        raise TruncatedError("the reading was cut off at max_tokens", attempts)
    # Opus 5.6 / Sonnet 5.6 stop here when the output never matched the schema; the text is
    # not a reading. (Compared as a string: the pinned SDK's StopReason predates it.)
    if str(message.stop_reason) == "schema_enforcement_failed":
        raise InvalidOutputError("the output never matched the reading schema", attempts)
    try:
        # The SDK types ``output_format`` as an instance of the type; ``messages.parse`` casts too.
        parsed = parse_response(output_format=cast(Any, output), response=message)
    except ValidationError as exc:
        raise InvalidOutputError(f"reading failed validation: {exc}", attempts) from exc
    for block in parsed.content:
        if block.type == "text" and isinstance(block.parsed_output, output):
            return block.parsed_output
    raise InvalidOutputError("the response had no text block to parse", attempts)
