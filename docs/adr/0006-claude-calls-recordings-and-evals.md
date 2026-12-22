# 0006: How Claude is called, recorded and evaluated

- Status: accepted
- Date: 2026-12-07

## Context
Phase 3 adds the real extractor. Three forces shape it:

1. **Stop reasons before parsing.** `client.messages.parse()` validates the text against the
   schema inside the SDK call. A response cut off at `max_tokens`, or a refusal, then raises a
   Pydantic error before our code can look at `stop_reason`, and the `usage` of that call is lost,
   so the monthly budget (spec C4) would undercount exactly the most expensive failures.
2. **CI must be free and offline**, yet prompt and parsing code should be tested against real
   model output, and a full eval over 51 boards in three modes should not cost three times over.
3. **The $10/month budget.** An Opus 5.5 read of a large board with adaptive thinking at `high`
   effort costs roughly 40 times a Haiku 5.5 read.

## Decision
- **Structured outputs through the SDK's own machinery, parsed after the checks.** The request
  sends the `WhiteboardReading` schema as `output_config.format`, transformed by the SDK helper
  that `messages.parse` uses. Requests are streamed (`messages.stream(...)` then
  `get_final_message()`) so a 32k `max_tokens` cap carries no HTTP-timeout risk. The extractor
  checks `stop_reason` (refusal, then `max_tokens`), charges the call to the budget ledger, and
  only then parses with the SDK's `parse_response`. No prefill, no "reply in JSON" text, no regex.
  CLAUDE.md's API rule is updated to say this.
- **Record raw responses, keyed by the request.** `ClaudeRequest.key` hashes everything that can
  change the answer: model, effort, `max_tokens`, prompt version and digest, schema digest, image
  SHA-256, today's date, timezone, feedback text and repeat number. A fixture is the API's raw
  `Message` JSON plus a summary of the request (no image data, no headers, no credentials).
  Replay goes through the same stop-reason checks and parsing as a live call. Because the fast-only
  and two-tier modes send identical first requests (and strong-only and the escalation send
  identical strong requests), recording once serves every mode.
- **Message Batches for first reads in evals.** Batch requests use the same parameters, so a
  batched answer is stored under the same key at half price. Alignment retries and escalations
  depend on the first read and are made live afterwards.
- **Budget guards for evals.** Eval calls are charged to the same ledger as the live loop and
  respect the monthly cap; `--max-cost` (default $3) caps a single run. The strong-only mode reads
  the real photos and every 5th synthetic board by default; two-tier escalations can reach any.
- **Exact metrics, no LLM judge.** Events are compared after the item rules, matched by date and
  fuzzy title; wrong-date events are counted separately.

## Consequences
- The extractor imports two helpers from `anthropic.lib._parse` (schema transform and
  `parse_response`). They are not part of the documented surface, so an SDK upgrade could move
  them; unit tests build real requests and parse real SSE streams through a mock HTTP transport,
  so a break shows up in CI.
- Any change to the prompt, schema, models or effort changes every key, which forces a
  re-record. That is intended: stale recordings can never pass silently.
- The reading cache is keyed by the exact image hash. A perceptual hash would also skip the daily
  re-read (spec C2) of an unchanged board, but could hide a one-digit edit; Phase 4 decides that
  together with the daily read.
