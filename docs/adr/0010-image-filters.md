# 0010: Tuned image filters for the fast tier

- Status: accepted
- Date: 2026-12-11

## Context
The first evals found that Haiku over-tags: only about a quarter of its `[?]`/`[!]` tags were
deserved (tag precision ~0.25). Each needless tag is a `[?]` event the user has to look at, and
enough of them escalate the reading to Opus at about 40x the cost. Real board photos suffer from
glare, uneven light, colour casts and soft focus, which a few classic image operations can
reduce. Which ones help depends on the camera, the room and the board, so they can't be fixed
in code, and they must never be required (CLAUDE.md rule 6) or change the image that recorded
fixtures are keyed on.

## Decision
- An image filter layer (`wbcal.vision.filters`) runs inside `prepare_image`, after the crop
  and resize and before JPEG encoding. Every filter is off by default; all-off returns the
  frame untouched, so the bytes and hash are unchanged.
- The chosen settings live in a JSON file (`WBCAL_IMAGE_FILTERS_FILE`, default under
  `WBCAL_STATE_DIR`), not in `.env`, because they are machine-chosen and carry their own
  provenance (photos, model, prompt, queries, cost). A missing file means no filters; a broken
  file is an error, not a silent fallback.
- `wbcal filters tune` chooses the settings with the fast tier only (`TierMode.FAST_ONLY`),
  minimising the number of tagged events after the item rules, with guards against filters that
  hide writing (no unread photos, no new alignment failures, at least 90% of the baseline's
  events). Greedy coordinate search from all off, with a hard query cap enforced at the
  transport. Before asking for the cap it shows an estimated cost per query from this machine's
  ledger, else the recorded eval reads.
- The same filtered image goes to both tiers: the image is prepared once per reading, and the
  user asked for the tuned result to be used every time Claude is sent the board.

## Consequences
- No change for anyone who doesn't tune: fixtures replay, eval numbers stand.
- The objective counts tags, not correctness. A filter could make Haiku confidently wrong; the
  event-count and alignment guards catch the obvious cases, and `wbcal eval --filters` (with
  `--record`) checks accuracy on labelled boards when it matters.
- Opus sees filtered images after an escalation. If evals show that hurts, a follow-up can send
  the strong tier the unfiltered image.
- Tuning runs are charged to the monthly budget under purpose `tune`.
