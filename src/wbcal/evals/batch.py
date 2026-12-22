"""Record first reads through the Message Batches API (half price; evals only, never live).

Batch requests use exactly the same parameters as live ones, so a batched response is stored
under the same fixture key and the eval run then replays it. Only the first read of each board
goes through the batch: the alignment retry and escalations depend on that read, so they are
made live afterwards (and recorded too).
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from anthropic import Anthropic
from anthropic.types.messages.batch_create_params import Request

from wbcal.budget import BudgetLedger, LedgerEntry, Purpose, TokenUsage, cost_of
from wbcal.extract.claude import ESTIMATE_USAGE
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.transport import FixtureStore, TransportResult
from wbcal.log import get_logger

log = get_logger(__name__)

CHUNK = 20
"""Requests per batch. Spending is only known when a batch ends, so a cap needs small batches."""


@dataclass(frozen=True)
class BatchOutcome:
    recorded: int = 0
    cost_usd: float = 0.0
    skipped: int = 0
    """Requests not sent because they might have crossed the cost cap."""


def record_batch(
    requests: Sequence[ClaudeRequest],
    client: Anthropic,
    store: FixtureStore,
    *,
    ledger: BudgetLedger | None = None,
    poll_seconds: float = 30.0,
    run_id: str = "",
    sleep: Callable[[float], None] = time.sleep,
    max_cost_usd: float | None = None,
    chunk: int = CHUNK,
) -> BatchOutcome:
    """Send every request not already recorded, ``chunk`` at a time, cheapest models first.

    Before each batch, the actual spend so far plus an estimate for the batch must fit under
    ``max_cost_usd``; a batch is cut down to what fits, and the rest is skipped.
    """
    left = list({r.key: r for r in requests if not store.has(r.key)}.values())
    left.sort(key=lambda r: cost_of(ESTIMATE_USAGE, r.model, batch=True))
    recorded, spent = 0, 0.0
    while left:
        size, estimate = 0, spent
        for request in left[:chunk]:
            estimate += cost_of(ESTIMATE_USAGE, request.model, batch=True)
            if max_cost_usd is not None and estimate > max_cost_usd:
                break
            size += 1
        if size == 0:
            log.warning("batch_cost_cap", spent_usd=round(spent, 4), skipped=len(left))
            break
        todo = {r.key: r for r in left[:size]}
        left = left[size:]
        count, cost = _record_chunk(todo, client, store, ledger, poll_seconds, run_id, sleep)
        recorded += count
        spent += cost
    return BatchOutcome(recorded, spent, len(left))


def _record_chunk(
    todo: dict[str, ClaudeRequest],
    client: Anthropic,
    store: FixtureStore,
    ledger: BudgetLedger | None,
    poll_seconds: float,
    run_id: str,
    sleep: Callable[[float], None],
) -> tuple[int, float]:
    """Send one batch and wait for it; return how many were recorded and what they cost."""
    batch = client.messages.batches.create(
        requests=[
            Request(custom_id=key, params=cast(Any, request.params()))
            for key, request in todo.items()
        ]
    )
    log.info("batch_submitted", batch_id=batch.id, requests=len(todo))
    while batch.processing_status != "ended":
        sleep(poll_seconds)
        batch = client.messages.batches.retrieve(batch.id)
        log.info("batch_progress", batch_id=batch.id, counts=batch.request_counts.to_dict())
    recorded, spent = 0, 0.0
    for item in client.messages.batches.results(batch.id):
        request = todo.get(item.custom_id)
        if request is None:
            continue
        if item.result.type != "succeeded":
            log.warning("batch_item_failed", key=item.custom_id[:12], type=item.result.type)
            continue
        message = item.result.message
        store.save(request, TransportResult(message=message, latency_s=0.0, batch=True))
        recorded += 1
        usage = TokenUsage.of(message.usage)
        cost = cost_of(usage, request.model, batch=True)
        spent += cost
        if ledger is not None:
            ledger.record(
                LedgerEntry(
                    at=dt.datetime.now(dt.UTC),
                    model=request.model,
                    purpose=Purpose.EVAL,
                    cost_usd=cost,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    run_id=run_id,
                )
            )
    return recorded, spent
