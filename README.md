# wbcal: a whiteboard calendar that syncs itself to Google Calendar

**Write on the wall, see it on your phone.** wbcal watches a hand-drawn whiteboard calendar with
a Raspberry Pi camera. When someone edits the board, Claude reads it into a typed contract,
deterministic code works out what changed, and the events land in Google Calendar a minute
later. No markers, templates or special layout on the board.

[![CI](https://github.com/mosmith3asu/llm-real2sim-calendar/actions/workflows/ci.yml/badge.svg)](https://github.com/mosmith3asu/llm-real2sim-calendar/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![tests](https://img.shields.io/badge/tests-771%20passing-brightgreen)
![coverage](https://img.shields.io/badge/coverage-93%25-brightgreen)
![mypy strict](https://img.shields.io/badge/mypy-strict-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

<p align="center">
  <a href="https://youtu.be/8EWYM9dkxX8">
    <img src="docs/images/video_thumbnail.jpg" width="640"
         alt="Watch the two-minute demo video on YouTube: a whiteboard calendar synced to Google Calendar">
  </a>
  <br>
  <b><a href="https://youtu.be/8EWYM9dkxX8">Watch the 2-minute demo</a></b>
</p>

Two clips from it, real takes on the Pi, sped up. First, a sticky note goes up and exactly one
read is sent. Then three messy events are written, and each lands on the right day:

<p align="center">
  <img src="docs/images/demo.webp" width="860"
       alt="Animation: the change detector ignores a person at the board, highlights only the new sticky note and sends one read after 15 still seconds; then three handwritten events appear in Google Calendar">
</p>

![The real whiteboard next to the Google Calendar month that wbcal wrote from it](docs/images/hero.jpg)

> **Status:** v1.0. It runs end to end on a Raspberry Pi with a USB webcam and syncs a real board.

## Contents

- [Why a whiteboard?](#why-a-whiteboard)
- [How it works](#how-it-works)
- [Research: accuracy per dollar](#research-accuracy-per-dollar)
  - [Experiment 1: model × effort](#experiment-1-model--effort)
  - [Experiment 2: escalation strategies](#experiment-2-escalation-strategies)
  - [Experiment 3: computer vision before the model](#experiment-3-computer-vision-before-the-model)
- [Engineering](#engineering)
- [Quick start](#quick-start)
- [Docs](#docs)

## Why a whiteboard?

A whiteboard on the kitchen wall is the fastest calendar there is: everyone in the house sees
it, anyone can add to it with no app or account, and it takes any format you like. Arrows
across a week, a sticky note for an appointment, a holiday in a different colour, a month name
written down the side. Its weakness is that it stays on the wall: it does not remind you, it is
not on your phone at work, and it cannot be shared.

wbcal keeps the board as the source of truth and mirrors it to Google Calendar:

- **Any layout.** Rolling grids, month grids, week lists, sticky notes. Claude works out the
  layout and which date each cell is; code then checks that the dates line up with a real
  calendar before anything is written.
- **Honest about doubt.** An item the model is unsure of becomes `[?] title`, one it cannot read
  becomes `[!] Unreadable Event`. Nothing is silently guessed or dropped.
- **Safe to leave running.** It only edits events it created, on a calendar you choose. Mass
  deletes and empty readings wait for a second reading that agrees. It stops at a monthly
  budget ($10 by default).
- **Cheap by design.** OpenCV decides *when* to look, so Claude is called once per real edit, not
  for someone walking past. A low-cost model reads first: about one cent for a dense real board.
  A second read by a stronger model happens only when the first looks shaky, and costs about
  19 cents on that board.

## How it works

![Overview: the Pi camera and OpenCV capture a stable change, Claude reads the board and escalates when uncertain, and Python code syncs Google Calendar behind guards](docs/images/overview.png)

The same steps on a real edit, a "Dentist 3:30pm" sticky note:

![Six-step pipeline with real images: camera frame, change mask, board crop, Claude's reading drawn on the board, the diff plan, and the Google Calendar result](docs/images/pipeline.jpg)

1. **Camera.** A Raspberry Pi webcam takes two frames a second.
2. **Change detection (OpenCV).** Each frame is lined up with the last board that was read, then
   compared. A read fires only when the board changed and has been still for 15 s, so the detector
   waits while someone is moving in front of it. Sensitivity presets are tuned on scripted scenarios
   ([vision docs](docs/vision.md)).
3. **Board crop.** The board region (four corners picked once in a browser with
   `wbcal board select`) is deskewed, resized and optionally cleaned with
   [image filters](docs/image-filters.md).
4. **Claude reads.** The crop goes to the Claude API with structured outputs. The answer is a
   `WhiteboardReading`, a versioned Pydantic contract ([`contract.py`](src/wbcal/contract.py)):
   layout, date anchors, and every event with its raw text, time, colour and legibility. If the
   reading looks shaky, the extractor **escalates** to a stronger re-read
   ([Experiment 2](#experiment-2-escalation-strategies)).
5. **Diff engine.** Plain Python compares the reading with the events wbcal owns and produces a
   `ChangePlan` (create, update, delete). Guards hold back suspicious plans. The model never
   decides what to write ([ADR 0001](docs/adr/0001-llm-reads-code-decides.md)).
6. **Google Calendar.** A calendar MCP server applies the plan; events carry a private
   `wbcal` tag so user-made events are never touched.

**The contract.** Claude has to fill in a typed Pydantic model, so nothing downstream parses free
text:

![The Dentist sticky note next to the BoardEvent fields Claude returned: title, raw text, start date, start time, legibility and confidence](docs/images/contract.png)

**The checks.** Python decides whether the dates fit a real calendar, which titles get a `[?]` or
`[!]` tag, and when to ask for a second read:

![Extraction flow from a changed board to a checked reading, with the meaning of the uncertain and unreadable tags](docs/images/reading_check.png)

The orchestration is a LangGraph state graph with SQLite checkpoints, so a crash or reboot
resumes mid-sync instead of double-writing.

Full flowchart of the read, with every check: [docs/extraction.md](docs/extraction.md).

## Research: accuracy per dollar

The engineering question behind wbcal: **how accurately can a vision LLM read a messy,
hand-drawn board, and what is the cheapest way to get there?** The levers are which model reads
first, how hard it thinks (effort), when and how to escalate to a second read, and what computer
vision does to the image before the model sees it.

**Measures.** Each reading is matched to the owner-confirmed truth for the board (same start
date, title close enough after normalising). From the matches:

- **F1** of events: the usual balance of precision and recall.
- **Score = (TP − FP − FN) / N**, with N the number of true events. It counts every missed event
  *and* every invented one against the reading, so it falls faster than F1 when a reading is
  noisy. A perfect reading scores 1; it can go below 0.
- **Cost** per board read, in USD at standard API prices, from the token counts of each call.

**Results at a glance**

| | |
|---|---|
| Most accurate on 52 boards | Opus 5.6 on every read: Score **0.948**, 6.0¢ per board |
| Cheapest on 52 boards | Haiku 5.5 alone: Score **0.881**, **0.25¢** per board |
| Best middle ground | Haiku first, Opus 5.6 re-reads the shaky ones: Score **0.903**, 0.94¢ per board |
| One dense real board, 9 model and effort pairs | Sonnet 5.5 medium gets 97% of the best Score at half its price |
| Lining frames up before comparing | One sticky note: false change cut from 15.3% to **0.6%** of the board |

![Score against cost per board for five ways of reading 52 boards](docs/images/eval_cost_vs_score.png)

### Experiment 1: model × effort

**Setup.** One real board ([`test_case_1`](test_cases/), a rolling 10-week grid photographed by
the Pi webcam, 29 scored events). Each of 3 models at 3 effort levels reads it 3 times on its
own, with no escalation: 27 reads, $2.75 in total. Run with `wbcal eval-grid` from the manual
`eval-grid` workflow; full report in
[docs/evals/2026-12-19-grid-no-escalation-test_case_1.md](docs/evals/2026-12-19-grid-no-escalation-test_case_1.md).

<p align="center">
  <img src="docs/images/grid_score_heatmap.png" width="49%" alt="Heatmap of Score by model and effort">
  <img src="docs/images/grid_gain_per_cost_heatmap.png" width="49%" alt="Heatmap of Score gained per extra cent compared with Haiku at low effort">
</p>

The left map is accuracy. The right map divides each pair's Score gain over the cheapest pair
(Haiku, low) by its extra cost in cents: how much accuracy each extra cent buys.

![Scatter of Score against cost on a log scale, with the Pareto frontier](docs/images/grid_cost_vs_score.png)

**What it shows**

- **Within Haiku, effort is nearly free accuracy.** Medium effort adds 0.126 Score for 0.05¢;
  high adds 0.149 for 0.35¢. Both are on the frontier and buy 16-200 times more Score per cent
  than any larger model.
- **Model size is the bigger jump, at 10-25 times the price.** Sonnet and Opus at medium or high
  reach 0.897-0.920, a level Haiku does not reach at any effort on this board.
- **Opus barely beats Sonnet.** Opus medium is the best cell (0.920) but costs twice Sonnet
  medium (0.897), and Opus high is no better than Sonnet high.
- **High effort does not always help.** Sonnet high equals Sonnet medium, and Opus high is below
  Opus medium.

**What this board suggests for the two tiers**

| Tier | Runs | Suggested | Why |
|---|---|---|---|
| Fast | every read | **Haiku 5.5, high effort** | Best Haiku Score (0.805, F1 0.941) for about 1.1¢ a read; the 0.3¢ over medium is spent on every read but buys the most accuracy per cent of any upgrade from medium. |
| Strong | escalations only | **Sonnet 5.5, medium effort** | 0.897 for about 10¢, on the frontier; Opus adds 0.023 for another 10¢ per escalation. |

The shipped defaults are still Haiku medium and Opus 5.5 high. One board and three reads per cell
is a small sample (several cells differ by less than one event per read), and this exact pair has
not been run on the 52 boards, so the defaults stay until an eval report supports a change.

### Experiment 2: escalation strategies

When the fast reading looks shaky (the dates do not line up, more than 20% of events are tagged
`[?]` or `[!]`, or the plan would trip the mass-delete guard), the extractor gets a second
opinion. *When* to escalate is fixed; *what the escalation does* is the strategy
([docs/escalation.md](docs/escalation.md), [ADR 0011](docs/adr/0011-escalation-strategies.md)):

![Escalation flow: the initial Haiku read is kept, re-read by Opus, re-read by Haiku at high effort, or re-read by Opus only on the tagged cells and merged](docs/images/escalation.png)

**Setup.** 52 boards with 402 events: 50 synthetic and 2 real. Haiku 5.5 at medium effort reads
first and Opus 5.6 at medium effort is the strong tier. One read per board, $1.73 in total. Full
report: [docs/evals/2026-12-22-tiers-extract_v2.md](docs/evals/2026-12-22-tiers-extract_v2.md).

| Mode | Score | F1 | Cost per board | Escalated boards: F1 before → after | Boards better / same / worse | Extra cost per escalation |
|---|---|---|---|---|---|---|
| Haiku only | 0.881 | 0.966 | $0.0025 | - | - | - |
| Haiku, then **model** (Opus) | **0.903** | 0.972 | $0.0094 | 0.939 → 0.990 | 4 / 1 / 0 | $0.0722 |
| Haiku, then **effort** (Haiku high) | 0.876 | 0.964 | $0.0029 | 0.939 → 0.928 | 1 / 3 / 1 | $0.0040 |
| Haiku, then **region** (Opus, tagged cells) | 0.881 | 0.966 | $0.0054 | 0.939 → 0.939 | 0 / 5 / 0 | $0.0299 |
| Opus only | **0.948** | 0.985 | $0.0604 | - | - | - |

![Bar charts: extra cost per escalation, change in F1 on the escalated boards, and the cost of each strategy on one messy real board](docs/images/escalation_strategies.png)

**On the real board alone** (`test_case_1`, 29 events, one read per mode). Haiku tagged 41% of its
events, so every strategy escalated:

| Mode on `test_case_1` | Correct / extra / missed | Score | F1 | Cost |
|---|---|---|---|---|
| Haiku only | 28 / 1 / 1 | 0.897 | 0.966 | $0.0076 |
| Haiku, then model | 29 / 1 / 0 | 0.966 | 0.983 | $0.1931 |
| Haiku, then effort | 26 / 2 / 3 | 0.724 | 0.912 | $0.0178 |
| Haiku, then region | 28 / 1 / 1 | 0.897 | 0.966 | $0.0692 |
| Opus only | 29 / 1 / 0 | 0.966 | 0.983 | $0.1854 |

**What it shows**

- **Only the model re-read helped.** It improved 4 of the 5 boards that escalated and made none
  worse, for about 7¢ per escalation. It stays the default strategy.
- **More effort from the same model did not pay off.** An
  [earlier run](docs/escalation.md#earlier-results-2026-12-12) on 51 boards had effort matching
  Opus at 1/23 of the cost, but that rested on one fixed board out of four. Adding one more real
  board reversed it.
- **Region re-reads changed no scores,** at 7 times the cost of an effort re-read.
- **Only 5 of 52 boards escalated,** so the gaps between strategies are small. Effort and Haiku
  alone differ by one event out of 402.

### Experiment 3: computer vision before the model

Computer vision does two jobs here: decide *when* a read is worth paying for, and make the image
easier to read.

**Change detection saves calls.** The detector compares each frame with the last board that was
read, ignores anything moving or blocking the board, and fires only after 15 s of stillness. On
the recorded takes, adding a sticky note sends one read and walking past sends none.

Real camera footage showed one weakness: the webcam refocused after the person stepped away, the
picture shifted by about 1.4 px, and every grid line looked like an edit. Lining the frames up
first (OpenCV `findTransformECC`) cut the changed area from 15.3% to 0.6% of the board, which is
just the note ([ADR 0013](docs/adr/0013-align-before-comparing.md)).

`wbcal tune` picks a sensitivity from scripted scenarios (missed edits against wasted calls); see [docs/vision.md](docs/vision.md) and
[ADR 0005](docs/adr/0005-change-detection-measure.md).

![Four views of the board: before, after the sticky note, changed pixels with frames compared as they are (every grid line lights up), and with frames lined up first (only the note)](docs/images/change_detection.jpg)

**Image filters for the fast tier.** Optional, off by default: background flattening, white
balance, local contrast, gamma, saturation and sharpening, never removing colour (a different
marker colour is a separate event). `wbcal filters tune --test-case` searches settings by
reading with Haiku and keeps the one with the fewest missed and invented events
([docs/image-filters.md](docs/image-filters.md), [ADR 0010](docs/adr/0010-image-filters.md)).

![The same board cells as captured and after example filters: faint marker becomes darker against a flatter white background](docs/images/image_filters.jpg)

How much the filters improve accuracy has not been measured yet, which is why they are off by
default.

### Limitations and next steps

- **Few real boards.** 50 of the 52 eval boards are synthetic. The next step is a held-out set of
  30 or more real photos with confidence intervals.
- **Read-to-read noise.** The same model and effort can differ by a few events between reads, which
  shows up as churn in the calendar. Voting or a stability check across reads would help.
- **Not measured yet:** image filters on against off, and a week of unattended running on the Pi
  (`wbcal report` collects those numbers).
- A default changes only when an eval report supports it.

## Engineering

| Area | What is used, and where |
|---|---|
| Vision LLM | Claude API with structured outputs into a Pydantic contract, explicit effort per tier, prompt caching, refusal and `max_tokens` handling ([`extract/`](src/wbcal/extract), [ADR 0006](docs/adr/0006-claude-calls-recordings-and-evals.md)) |
| Computer vision | OpenCV change detection, board finding and deskewing, grid-line detection for overlays, image filters ([`vision/`](src/wbcal/vision)) |
| Orchestration | LangGraph state graph with SQLite checkpoints and crash recovery ([`pipeline/`](src/wbcal/pipeline), [ADR 0007](docs/adr/0007-pipeline-graph-and-calendar-mcp.md)) |
| Tools for agents | An MCP server for calendar operations, also usable from Claude Desktop or Claude Code ([setup](docs/setup/mcp.md)) |
| Calendar | Google Calendar API with least-privilege OAuth and event ownership tags ([ADR 0003](docs/adr/0003-least-privilege-calendar-access.md), [ADR 0004](docs/adr/0004-event-identity-and-edit-tracking.md)) |
| Evaluation | Eval harness over 50 synthetic and 2 real boards; recorded responses replay for free in CI; model × effort grid and escalation comparisons from manual workflows ([`evals/`](src/wbcal/evals), [docs/evals](docs/evals)) |
| Edge deployment | Raspberry Pi with USB or Pi camera, systemd service with watchdog, multi-arch Docker image ([setup](docs/setup/raspberry-pi.md), [ADR 0009](docs/adr/0009-raspberry-pi-deployment.md)) |
| Observability | `structlog` with a run id; tokens and dollars logged for every Claude call; monthly budget ledger |
| Tooling | uv, ruff, mypy `--strict`, pytest + hypothesis, pre-commit, detect-secrets, GitHub Actions |

**Testing and CI**

- **771 tests, 93% branch coverage, about a minute, fully offline.** The default run never calls
  Claude or Google: every external dependency (`FrameSource`, `Extractor`, `CalendarBackend`) is
  a protocol with a fake, so the whole pipeline runs on a laptop with no hardware or network.
- **CI on every push:** lint, format, `mypy --strict` and a secrets scan, then tests on Linux
  (Python 3.12 and 3.13), macOS and Windows. PR CI never spends API money.
- **Live runs are separate and opt-in:** `--run-live` tests, and manual `eval-live` and
  `eval-grid` workflows with their own spending caps.
- **Simulation first:** synthetic boards and scripted camera scenarios (`wbcal synth`,
  `wbcal simulate`) exercise change detection and the diff engine end to end.

**Design decisions** are written down as [13 architecture decision records](docs/adr/), and the
product rules as a [behaviour spec](docs/spec.md) that code is checked against.

## Quick start

Try it with no accounts at all:

```bash
git clone https://github.com/mosmith3asu/llm-real2sim-calendar && cd llm-real2sim-calendar
uv sync                           # installs Python 3.12+ and everything else
uv run pytest                     # offline, no credentials needed
uv run wbcal simulate             # full pipeline on scripted scenarios, offline and free
uv run wbcal eval                 # score the extractor from recorded responses (free)
uv run wbcal tune --source tests/data/scenarios/two_edits.yaml   # pick a sensitivity, offline
```

Then connect your own Claude account and Google Calendar (about 15 minutes, once):

```bash
ant auth login                    # or put ANTHROPIC_API_KEY in .env (docs/setup/anthropic.md)
# create a Google OAuth "Desktop app" client: docs/setup/google-calendar.md, steps 1-3
uv run wbcal init                 # .env, timezone, Google sign-in, creates a "Whiteboard" calendar
uv run wbcal doctor --online      # checks everything end to end
uv run wbcal run --once tests/data/real/sample_board_2026-11.jpg --dry-run   # ~$0.01, writes nothing
uv run wbcal run --dry-run        # watch the webcam and print what would change
uv run wbcal run                  # keep the calendar in sync
uv run wbcal status               # health, last reading, spend this month
```

Events go to a calendar you choose: a new one made by `wbcal calendars create "<name>"`
(recommended, narrowest permission), or an existing one you own via
`wbcal calendars use "<name>"`. See [choose the target calendar](docs/setup/google-calendar.md#5-choose-the-target-calendar).

Setup guides:
[Claude API](docs/setup/anthropic.md) ·
[Google Calendar](docs/setup/google-calendar.md) ·
[Calendar MCP server](docs/setup/mcp.md) ·
[Raspberry Pi](docs/setup/raspberry-pi.md)

### On a Raspberry Pi

A Pi with a USB webcam or a camera module runs the sync as a systemd service that restarts
itself, waits for the clock after a reboot, and pings a watchdog; a multi-arch Docker image is
the alternative.

```bash
./scripts/install-pi.sh --from ~/wbcal-setup   # .env and secrets/ copied from your PC
.venv/bin/wbcal report --days 7                # per-day FPS, CPU, memory, calls and cost
```

## Docs

- [Behaviour spec](docs/spec.md) and [implementation plan](docs/implementation-plan.md)
- [How the board is read (flowchart)](docs/extraction.md)
- [Escalation strategies](docs/escalation.md)
- [Computer vision and synthetic boards](docs/vision.md)
- [Image filters](docs/image-filters.md)
- [Eval reports](docs/evals/) and [test cases](test_cases/)
- [Recording the demo video](docs/demo-video.md) (`wbcal demo`)
- [Changelog](CHANGELOG.md)
- [Tooling research](docs/research/tooling.md) and [architecture decisions](docs/adr/)
- [Working rules](CLAUDE.md) and [contributing](CONTRIBUTING.md)

The charts and photo figures in this README are drawn by
[`scripts/readme_figures.py`](scripts/readme_figures.py) from the eval reports and a `wbcal demo`
run. The diagrams and the animation come from the demo video.

## License

MIT. See [LICENSE](LICENSE).
