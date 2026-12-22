# Escalation strategies

When the fast tier's reading looks shaky, the extractor escalates (spec M2): the date check
failed after its one retry, more than `WBCAL_ESCALATE_UNCERTAIN_RATIO` (default 20%) of the
events are tagged `[?]` or `[!]`, or the plan would trip the mass-delete guard. *When* to escalate
is the same for every strategy. *What the escalation does* is the strategy, set with
`WBCAL_ESCALATION_STRATEGY`. See [ADR 0011](adr/0011-escalation-strategies.md) for why.

| Strategy | Setting | What happens | Tier recorded |
|---|---|---|---|
| Model (default) | `model` | The strong model (`WBCAL_MODEL_STRONG`, Opus 5.5) re-reads the whole board. Its reading replaces the fast one in full. | `strong` |
| Effort | `effort` | The fast model re-reads the whole board at `WBCAL_EFFORT_ESCALATED` (default `high`, fast tier reads at `medium`). Its reading replaces the fast one in full. | `boosted` |
| Region | `region` | The strong model re-reads only the cells that hold tagged items, given the fast reading's checked grid. Code swaps the fast reading's items in those cells for the re-read ones and keeps the rest. | `region` |

`model` is the original behaviour and stays the default, so nothing changes until you opt in. It
is also the only strategy that improved accuracy in the [latest results](#results-2026-12-22).

![Escalation flow for the three strategies](images/escalation.png)

## Region escalation in detail

1. **Cells.** Every cell occupied by a `[?]` or `[!]` item (its anchors, or the cells of its dates
   when the model gave none).
2. **Request.** The strong model gets the same board photo, an enlarged crop around those cells,
   the fast reading's layout and cell dates as JSON, and the list of cells. Its system prompt is
   the versioned [`region_v1`](../src/wbcal/prompts/region_v1.md); its answer is a
   `RegionReading` (events only) through structured outputs, parsed after the `stop_reason`
   check like every other read.
3. **Crop.** The box around the cells plus one cell of margin, estimated from an even grid over
   the board image, enlarged up to 3x. It is approximate (labels and margins shift real grids),
   so the prompt says to place items using the full photo. No crop is sent when the box would
   cover more than half the board.
4. **Merge.** Items in the fast reading that touch any of those cells are dropped, clear ones
   included, and the re-read items that touch them are added. Re-read items outside the cells
   are ignored. Layout and anchors stay the fast reading's, so the date check result is
   unchanged.

Region escalation trusts the fast reading's grid. It falls back to a whole-board `model`
re-read, and says so in the escalation reasons, when:

- the date check failed (the grid itself is in doubt);
- nothing is tagged (only a guard check asked for the escalation);
- the caller's guard check asked for it (a held mass delete is about items that went missing,
  which a re-read of tagged cells cannot settle).

## The guard escalation

When the pipeline's plan trips the mass-delete guard (spec S5), it asks the extractor for a
strong re-read (`escalate()`). That is always a whole-board `model` re-read, whatever the
strategy, and it now also happens after an `effort` or `region` escalation, since neither was a
whole-board strong read.

## Comparing them

`wbcal eval` has a mode per strategy, so one run compares them on the same boards:

```bash
uv run wbcal eval --mode fast --mode tiered-model --mode tiered-effort --mode tiered-region \
    --record --report-dir docs/evals
```

- `tiered` uses `WBCAL_ESCALATION_STRATEGY`; `tiered-model`, `tiered-effort` and
  `tiered-region` force one strategy. They are not in the default modes, so CI's replay of the
  committed recordings is unchanged.
- Every tiered mode makes the same first read, so it is recorded once and replayed for the
  others. A comparison only pays for the escalations: about 4 of 51 boards at the default 20%
  threshold. `tiered-model` reuses the existing recordings and costs nothing.
- To see each strategy on more boards, lower the threshold for the run, for example
  `WBCAL_ESCALATE_UNCERTAIN_RATIO=0` escalates every board with at least one tagged item.
- The report's **Escalation strategies** table scores only the boards that escalated, before
  (fast reading) and after (escalated reading): F1, boards better / same / worse, and the extra
  cost per escalation. The summary table gives each mode's overall F1, cost per board and
  escalation rate.

`--plots DIR` also draws the comparison as charts: cost per board against F1 (with the
frontier), each escalated board better / same / worse per strategy, and the token split of one
escalation per strategy. For a single photo, `wbcal extract <photo> --mode tiered-region
--escalate-above 0 --save DIR` forces a strategy, `wbcal overlay ... --region` draws the cells
and crop it re-read, and `wbcal plot-cost` charts what each saved reading cost.

## Results (2026-12-22)

`eval-live` run 50983787319 (extract_v2, 52 boards with 402 events, Haiku 5.5 medium first, Opus
5.6 medium as the strong tier, the same 5 boards escalate in every mode). Full report:
[evals/2026-12-22-tiers-extract_v2.md](evals/2026-12-22-tiers-extract_v2.md).

| Mode | Score | F1 | Cost per board | Escalated boards: F1 before -> after | Better / same / worse | Extra cost per escalation |
| --- | --- | --- | --- | --- | --- | --- |
| Fast only | 0.881 | 0.966 | $0.0025 | - | - | - |
| Two-tier, model escalation | 0.903 | 0.972 | $0.0094 | 0.939 -> 0.990 | 4 / 1 / 0 | $0.0722 |
| Two-tier, effort escalation | 0.876 | 0.964 | $0.0029 | 0.939 -> 0.928 | 1 / 3 / 1 | $0.0040 |
| Two-tier, region escalation | 0.881 | 0.966 | $0.0054 | 0.939 -> 0.939 | 0 / 5 / 0 | $0.0299 |
| Strong only | 0.948 | 0.985 | $0.0604 | - | - | - |

Only the model re-read helped, so it stays the default. Five escalated boards is still a small
sample.

## Earlier results (2026-12-12)

These used Opus 5.5 at high effort and did not include `test_case_1`. The run above did not
confirm the effort result.

`eval-live` run 49004273503 (extract_v2, 51 boards, the same 4 boards escalate in every mode,
$0.11 paid; the fast reads were replayed from run 47978855497):

| Mode | F1 | Cost per board | Escalated boards: F1 before -> after | Better / same / worse | Extra cost per escalation |
| --- | --- | --- | --- | --- | --- |
| Fast only | 0.966 | $0.0024 | - | - | - |
| Two-tier, model escalation | 0.969 | $0.0069 | 0.900 -> 0.950 | 1 / 3 / 0 | $0.0570 |
| Two-tier, effort escalation | 0.969 | $0.0026 | 0.900 -> 0.950 | 1 / 3 / 0 | $0.0025 |
| Two-tier, region escalation | 0.966 | $0.0043 | 0.900 -> 0.900 | 0 / 4 / 0 | $0.0247 |

Effort escalation fixed the same board Opus fixed (`board_045`, a wrong date) for about 1/23 of
the cost. Region escalation changed no score on these boards (`board_045` kept its wrong date)
and cost about ten times the effort re-read. Four escalated boards is a
small sample, so the default stayed `model`.

From the GitHub Actions tab, the `eval-live` workflow takes the same modes, for example
`fast tiered-model tiered-effort tiered-region`, and its `reuse_run` input replays an earlier
run's recordings so only the new escalations are paid for.
