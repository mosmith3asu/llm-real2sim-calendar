"""The two-tier extractor against a scripted transport (no network)."""

from __future__ import annotations

import datetime as dt

import pytest

from tests.extract_helpers import (
    CONFIG,
    FAST,
    RULES,
    STRONG,
    TODAY,
    good_reading,
    misaligned,
    mostly_uncertain,
    tiny_image,
)
from wbcal.budget import BudgetExceededError, BudgetLedger, LedgerEntry, Limits, Purpose
from wbcal.extract import (
    ClaudeExtractor,
    InvalidOutputError,
    RefusalError,
    Tier,
    TierMode,
    TruncatedError,
)
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest

NOW = dt.datetime(2026, 11, 5, 12, tzinfo=dt.UTC)


def extractor(transport: ScriptedTransport, **kw: object) -> ClaudeExtractor:
    return ClaudeExtractor(transport, CONFIG, RULES, clock=lambda: NOW, **kw)  # type: ignore[arg-type]


def test_clean_fast_read_does_not_escalate() -> None:
    transport = ScriptedTransport({FAST: fake_message(good_reading())})
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert result.tier is Tier.FAST
    assert result.model == FAST
    assert not result.escalated
    assert result.alignment.ok
    assert len(result.rendered.events) == 5
    assert [r.model for r in transport.requests] == [FAST]
    assert result.cost_usd > 0


def test_alignment_failure_is_retried_once_with_feedback() -> None:
    def respond(request: ClaudeRequest) -> object:
        bad = request.feedback is None
        return fake_message(misaligned(good_reading()) if bad else good_reading())

    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert [r.feedback is not None for r in transport.requests] == [False, True]
    assert "Monday" in (transport.requests[1].feedback or "")
    assert result.alignment.ok
    assert not result.escalated
    assert [a.with_feedback for a in result.attempts] == [False, True]


def test_alignment_failing_twice_escalates_to_the_strong_tier() -> None:
    def respond(request: ClaudeRequest) -> object:
        if request.model == FAST:
            return fake_message(misaligned(good_reading()))
        return fake_message(good_reading(), model=STRONG)

    transport = ScriptedTransport(respond)  # type: ignore[arg-type]
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert [r.model for r in transport.requests] == [FAST, FAST, STRONG]
    assert result.tier is Tier.STRONG
    assert result.model == STRONG
    assert result.alignment.ok
    # Misaligned items are tagged [?], so the tagged share trips too.
    assert result.escalation_reasons[0] == "date-alignment check failed after one retry"
    assert result.fast_rendered is not None
    assert not result.fast_rendered.alignment.ok
    # The strong reading is used in full, and its descriptions name the strong model (R11).
    assert all(STRONG in e.fields.description for e in result.rendered.events)


def test_too_many_tagged_items_escalate() -> None:
    transport = ScriptedTransport(
        {
            FAST: fake_message(mostly_uncertain(good_reading())),
            STRONG: fake_message(good_reading(), model=STRONG),
        }
    )
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert result.tier is Tier.STRONG
    assert result.escalation_reasons == ("40% of events tagged [?] or [!] (threshold 20%)",)


def test_tagged_ratio_at_the_threshold_does_not_escalate() -> None:
    one_uncertain = good_reading()
    events = [one_uncertain.events[0].model_copy(update={"confidence": 0.3})]
    events += one_uncertain.events[1:]
    transport = ScriptedTransport(
        {FAST: fake_message(one_uncertain.model_copy(update={"events": events}))}
    )
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert result.rendered.tagged_ratio == pytest.approx(0.2)
    assert not result.escalated


def test_guard_check_escalates() -> None:
    transport = ScriptedTransport(
        {FAST: fake_message(good_reading()), STRONG: fake_message(good_reading(), model=STRONG)}
    )
    ex = extractor(transport, escalation_check=lambda rendered: "plan trips the delete guard")
    result = ex.extract(tiny_image(), TODAY)
    assert result.escalation_reasons == ("plan trips the delete guard",)
    assert result.tier is Tier.STRONG


def test_fast_only_mode_never_escalates() -> None:
    transport = ScriptedTransport({FAST: fake_message(mostly_uncertain(good_reading()))})
    result = extractor(transport, mode=TierMode.FAST_ONLY).extract(tiny_image(), TODAY)
    assert result.tier is Tier.FAST
    assert not result.escalated


def test_strong_only_mode_reads_with_the_strong_model() -> None:
    transport = ScriptedTransport({STRONG: fake_message(good_reading(), model=STRONG)})
    result = extractor(transport, mode=TierMode.STRONG_ONLY).extract(tiny_image(), TODAY)
    assert [r.model for r in transport.requests] == [STRONG]
    assert [r.effort for r in transport.requests] == ["high"]
    assert result.tier is Tier.STRONG


def test_failed_escalation_keeps_the_fast_reading() -> None:
    transport = ScriptedTransport(
        {
            FAST: fake_message(mostly_uncertain(good_reading())),
            STRONG: fake_message("", model=STRONG, stop_reason="refusal"),
        }
    )
    result = extractor(transport).extract(tiny_image(), TODAY)
    assert result.tier is Tier.FAST
    assert result.escalated
    assert [a.model for a in result.attempts] == [FAST, STRONG]


@pytest.mark.parametrize(
    ("message", "error"),
    [
        (fake_message("I can't help with that.", stop_reason="refusal"), RefusalError),
        (fake_message('{"layout": {"descr', stop_reason="max_tokens"), TruncatedError),
        (fake_message('{"layout": 3}'), InvalidOutputError),
        (
            # Even text that parses is not a reading when the schema wasn't enforced.
            fake_message(good_reading(), stop_reason="schema_enforcement_failed"),
            InvalidOutputError,
        ),
    ],
)
def test_unusable_responses_raise_and_are_still_charged(message: object, error: type) -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=10))
    transport = ScriptedTransport({FAST: message})  # type: ignore[dict-item]
    with pytest.raises(error) as info:
        extractor(transport, ledger=ledger).extract(tiny_image(), TODAY)
    assert len(info.value.attempts) == 1
    assert len(ledger.entries) == 1
    assert ledger.entries[0].cost_usd > 0


def test_truncated_json_is_reported_as_truncation_not_a_parse_error() -> None:
    """Regression: parse-then-check would raise a validation error and lose the usage."""
    transport = ScriptedTransport({FAST: fake_message("{", stop_reason="max_tokens")})
    with pytest.raises(TruncatedError):
        extractor(transport).extract(tiny_image(), TODAY)


def test_same_image_is_read_once() -> None:
    transport = ScriptedTransport({FAST: fake_message(good_reading())})
    ex = extractor(transport)
    first = ex.extract(tiny_image(), TODAY)
    again = ex.extract(tiny_image(), TODAY)
    assert len(transport.requests) == 1
    assert again.from_cache
    assert again.attempts == ()
    assert again.rendered == first.rendered
    ex.extract(tiny_image(seed=1), TODAY)
    assert len(transport.requests) == 2


def test_budget_blocks_the_call_before_it_is_made() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=1.0))
    ledger.record(
        LedgerEntry(NOW, STRONG, Purpose.LIVE, 0.999, 0, 0, 0, 0)  # month almost spent
    )
    transport = ScriptedTransport({FAST: fake_message(good_reading())})
    with pytest.raises(BudgetExceededError):
        extractor(transport, ledger=ledger).extract(tiny_image(), TODAY)
    assert transport.requests == []


def test_every_call_is_charged_to_the_ledger() -> None:
    ledger = BudgetLedger(None, Limits(monthly_budget_usd=10))
    transport = ScriptedTransport(
        {
            FAST: fake_message(misaligned(good_reading())),
            STRONG: fake_message(good_reading(), model=STRONG),
        }
    )
    result = extractor(transport, ledger=ledger, purpose=Purpose.EVAL).extract(tiny_image(), TODAY)
    assert [e.model for e in ledger.entries] == [FAST, FAST, STRONG]
    assert {e.purpose for e in ledger.entries} == {Purpose.EVAL}
    assert sum(e.cost_usd for e in ledger.entries) == pytest.approx(result.cost_usd)


def test_escalate_reads_with_the_strong_tier_and_replaces_the_cache() -> None:
    transport = ScriptedTransport(
        {FAST: fake_message(good_reading()), STRONG: fake_message(good_reading(), model=STRONG)}
    )
    ex = extractor(transport)
    image = tiny_image()
    ex.extract(image, TODAY)
    strong = ex.escalate(image, TODAY, "plan trips the guard")
    assert (strong.tier, strong.model) == (Tier.STRONG, STRONG)
    assert strong.escalation_reasons == ("plan trips the guard",)
    assert [r.model for r in transport.requests] == [FAST, STRONG]
    again = ex.extract(image, TODAY)
    assert again.from_cache and again.tier is Tier.STRONG
