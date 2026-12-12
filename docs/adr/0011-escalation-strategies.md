# 0011: Escalation strategies (model, effort, region)

- Status: proposed
- Date: 2026-12-12

## Context
The two-tier extractor escalates a shaky fast reading by re-reading the whole board with Opus
5.5 (spec M2). The extract_v2 eval put a number on that: Opus costs about 36x Haiku per board
($0.087 vs $0.0024) for +0.006 F1, and only about 8% of boards escalate. Most of the cost of a
read is generated tokens (about 90% on a Haiku read), so a whole-board Opus re-read pays to
re-write every event, including the ones Haiku already read clearly. We want to compare cheaper
ways to escalate against that baseline, with data, without changing what the app does today.

## Decision
- `WBCAL_ESCALATION_STRATEGY` picks what an escalation does: `model` (whole-board strong
  re-read, the default and the original behaviour), `effort` (whole-board re-read by the fast
  model at `WBCAL_EFFORT_ESCALATED`, default `high`), or `region` (the strong model re-reads only
  the cells holding tagged items, and code merges them into the fast reading).
- When to escalate does not change: the same three triggers apply to every strategy.
- Region escalation gets its own versioned prompt (`region_v1`) and output model
  (`RegionReading`, events only). `WhiteboardReading` and `SCHEMA_VERSION` are untouched, the
  merged result is still a `WhiteboardReading`, and nothing downstream of the extractor changes
  (CLAUDE.md rule 2). Which items to replace is decided by code from cell positions, never by
  the model (rule 1).
- Region escalation trusts the fast grid, so it falls back to `model` when the date check
  failed or a guard asked for the escalation. The pipeline's guard-triggered `escalate()` is
  always a whole-board strong read, and now also follows an `effort` or `region` escalation.
- The crop sent with a region re-read is estimated from an even grid with one cell of margin,
  because the contract has no pixel coordinates. The full photo is always sent too, and the
  prompt says to place items with it.
- Evals get `tiered-model`, `tiered-effort` and `tiered-region` modes that force one strategy
  and share the first read, plus an "Escalation strategies" table that scores escalated boards
  before and after. They are opt-in, so CI's replay of committed recordings is unchanged.

## Consequences
- A strategy comparison costs only its escalations. With the default threshold that is about 4
  boards, too few to conclude much; lowering `WBCAL_ESCALATE_UNCERTAIN_RATIO` for the eval run
  gives each strategy more boards to show what it does.
- Changing the default strategy is a model/threshold change under CLAUDE.md and needs an eval
  report that supports it.
- Region re-reads can miss an event that only spans into a disputed cell from outside it, or
  mis-place an item if the crop is far off; the eval's per-board results show both.
- The region prompt is shorter than the minimum cacheable prefix on some models, so its system
  prompt may not be cached. Its input is small next to Opus output, so this is noted, not fixed.
