# Evals

`wbcal eval` scores the Claude extractor against labelled boards and writes a report here as
`<date>-<model>-<prompt>.md`. Reports are the evidence for model, threshold and prompt changes
(CLAUDE.md: change models or thresholds only with an eval report that supports the change).

## Boards

| Set | Where | Truth |
|---|---|---|
| Real photos | `tests/data/real/*.jpg` | `<name>.truth.yaml`, labelled by hand |
| Test cases | `test_cases/test_case_N/` (`wbcal eval --dataset test_cases`) | `<name>.truth.yaml`, confirmed by the board's owner |
| Synthetic | `tests/data/synthetic/board_NNN/` (50 boards) | `truth.json`, exact |

Both are compared *after* the item rules, i.e. as the events that would land in the calendar.

## Running it

```bash
uv run wbcal eval                                  # replay recorded responses: free, offline
uv run wbcal eval --require-all                    # as CI does: fail if any board has no recording
uv run wbcal eval --record --batch --report-dir docs/evals   # record what is missing (costs money)
uv run wbcal eval --mode fast --limit 5            # a quick look
uv run wbcal eval --record --repeat 2 --mode fast  # read-to-read agreement
uv run wbcal eval --record --mode tiered-model --mode tiered-effort --mode tiered-region
                                                   # compare escalation strategies (escalation.md)
```

Recordings live in `tests/data/recorded/<prompt version>/`, one JSON file per request. Any change
to the prompt, schema, model or effort changes the request key, so a re-record is needed after
it (say so in the PR; it costs money). `--rerecord` replaces existing recordings.

`--record` needs `ant auth login` or `ANTHROPIC_API_KEY`. Every call is charged to the same
monthly ledger as the live loop (`WBCAL_MONTHLY_BUDGET_USD`, default $10), and `--max-cost`
(default $3) stops a single run early. Batched first reads go out 20 at a time and count toward
the same cap.

### Expected cost of a full run

Rough figures from the pricing table in `src/wbcal/budget.py`, before the first measured run:

| Mode | Boards | Per board | Total |
|---|---|---|---|
| Fast only (Haiku 5.5, medium) | 51 | ~$0.005 | ~$0.25 |
| Strong only (Opus 5.5, high) | 11 (real + every 5th synthetic) | ~$0.15-0.30 | ~$2-3 |
| Two-tier | 51 | reuses both, plus escalations | escalation rate x ~$0.2 |

`--batch` halves the first reads. The first report will replace these estimates with measured
numbers.

## Model x effort grid

`wbcal eval-grid` answers "how good and how costly is each model at each effort?" on the
labelled test cases in `test_cases/`. By default each of the 9 cells is one model (Haiku,
Sonnet, Opus 5.5) at one effort (low, medium, high) reading the board on its own: no escalation,
no second tier. Use `--repeat N` to read each board N times per cell and see how reads vary. It
prints three 3x3 matrices: accuracy (event F1, with the standard deviation between reads), net
score (`(TP - FP - FN) / N`, N = truth events, so every missed and every extra event costs 1/N)
and cost per board, plus a detail table (precision, recall, worst and best read, time accuracy, latency).

`--escalate` runs each cell instead as the first read of the normal two-tier read, escalating
with `--strategy` (default `model`) to the strong tier from settings. On test_case_1 every cell
escalated to the same Opus re-read (2026-12-18, $1.01), so all cells ended up with the same
reading; that is why the default is no escalation.

```bash
uv run wbcal eval-grid                                   # replay: free, needs recordings
uv run wbcal eval-grid --record --max-cost 2 \
    --report-dir docs/evals --plots docs/evals/plots     # record what is missing (costs money)
uv run wbcal eval-grid --record --repeat 3               # 3 reads per cell (reads are noisy)
uv run wbcal eval-grid --record --escalate               # cells as first reads of two-tier reads
uv run wbcal eval-grid --case test_cases/test_case_1 --model claude-haiku-5-5 --effort low
```

`--report-dir` writes `<date>-grid-<prompt>.md`, `.csv` and `.json` (the JSON holds the
matrices) and `<date>-grid-<prompt>-reads.jsonl`: one raw record per read with the full API
response of every call, the reading, the events it would create and its correct / extra /
missed counts, so any measure can be recomputed without new reads. By default (`--thinking
summarized`) each response also carries a readable summary of the model's reasoning in its
`thinking` blocks (copied to each call's `thinking` field). The API never returns the raw chain
of thought, only this summary, and the summary costs nothing extra; `--thinking omitted` turns
it off. Outside the grid, `WBCAL_THINKING_DISPLAY=summarized` does the same for every call. `--plots` writes accuracy, net score and cost heatmaps. `--strategy effort|region` swaps the
escalation strategy. Rough cost of one full grid, one read per cell on one board: about
$0.50-1.00 at standard prices (Opus and Sonnet reads dominate); `--max-cost` (default $3) caps
it. The manual `eval-grid` workflow runs the same thing in GitHub Actions.

## What the report shows

| Metric | Meaning |
|---|---|
| F1 / precision / recall | Events matched by date and similar title (rapidfuzz ratio >= 60) |
| Date accuracy | Of events found by title, the share on the right date |
| All dates anchored | Boards where the anchored dates equal the dates on the board |
| Title similarity | Mean title ratio (0-100) of matched events |
| Time accuracy | Matched timed events with the right start and end |
| Tag precision / recall | Whether `[?]`/`[!]` went to the items that deserved them: items the truth marks unclear, and clear items whose title (similarity < 90) or time was misread |
| Escalated | Share of two-tier reads that went to the strong model, and why |
| Cost / latency | Per board, at standard prices from recorded `usage` |
| Agreement | F1 between repeated reads of the same board (`--repeat`) |

## Phase 3 is done when

A committed report justifies the tiers, the escalation threshold and the prompt; the sample
board's dates are 100% correct (its "All dates anchored" is yes and date accuracy is 100%); and
CI replays recordings only.
