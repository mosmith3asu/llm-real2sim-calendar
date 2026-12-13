# llm-real2sim-calendar

**Keep Google Calendar in sync with a hand-drawn whiteboard calendar.** A Raspberry Pi camera
watches the board; when OpenCV sees a real change, Claude reads the board into a typed contract,
and a deterministic diff engine updates Google Calendar.

[![CI](https://github.com/mosmith3asu/llm-real2sim-calendar/actions/workflows/ci.yml/badge.svg)](https://github.com/mosmith3asu/llm-real2sim-calendar/actions/workflows/ci.yml)

> **Status:** Phases 0-6 are in place: foundations, the contract and diff engine, synthetic
> boards and change detection, the two-tier Claude extractor with its eval harness, the
> LangGraph pipeline with the calendar MCP server, the real Google Calendar connection with
> guided setup and the live loop, and Raspberry Pi deployment (camera, systemd service, Docker
> image). The week-long run on a Pi is under way; its numbers go in
> [On a Raspberry Pi](#on-a-raspberry-pi). See the [implementation plan](docs/implementation-plan.md).

```mermaid
flowchart LR
    A[Camera] -->|stable change| B[OpenCV<br/>change detection]
    B --> C[Claude API<br/>vision + structured output]
    C -->|WhiteboardReading| D[Diff engine]
    D -->|ChangePlan| E[Calendar MCP server]
    E --> F[(Google Calendar)]
```

## What this project demonstrates

- **LLM integration done carefully:** Claude vision with structured outputs into a versioned
  Pydantic contract, explicit effort and refusal handling, prompt caching, cost logging.
- **Measured quality:** an eval harness over synthetic and real boards, comparing models and
  prompts on precision, recall, field accuracy, latency and cost.
- **Works with any hand-drawn layout:** Claude reads the grid, aligns it to real dates, and
  code double-checks the alignment. Unclear items are created as `[?] title` or
  `[!] Unreadable Event` instead of being guessed or dropped.
- **Agent tooling:** a LangGraph pipeline with checkpointing and crash recovery, and
  an MCP server for calendar operations that also works from Claude Desktop or Claude Code.
- **Computer vision that saves money:** change detection with tunable sensitivity, so Claude is
  called once per real edit and never for someone walking past. No markers on the board.
- **Simulation-first engineering:** every external dependency (camera, model, calendar) has a
  fake, so the whole pipeline runs and is tested on a laptop with no hardware or network.
- **Production hygiene:** uv, ruff, mypy, pytest + hypothesis, pre-commit, GitHub Actions,
  Docker, least-privilege OAuth, dry-run by default.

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
The app only ever changes events it created, and stops calling Claude at the monthly budget
(`WBCAL_MONTHLY_BUDGET_USD`, $10 by default).

Setup guides:
[Claude API](docs/setup/anthropic.md) ·
[Google Calendar](docs/setup/google-calendar.md) ·
[Calendar MCP server](docs/setup/mcp.md) ·
[Raspberry Pi](docs/setup/raspberry-pi.md)

## On a Raspberry Pi

A Pi with a USB webcam or a camera module runs the sync as a systemd service that restarts itself, waits for
the clock after a reboot, and pings a watchdog; a multi-arch Docker image is the alternative.

```bash
./scripts/install-pi.sh --from ~/wbcal-setup   # .env and secrets/ copied from your PC
.venv/bin/wbcal report --days 7                # per-day FPS, CPU, memory, calls and cost
```

Full guide: [Raspberry Pi setup](docs/setup/raspberry-pi.md).

Measured over a week of unattended running (Raspberry Pi model, camera and dates to be filled
in from `wbcal report --days 7`):

| Detector FPS | CPU (% of one core) | Memory | Claude calls/day | Cost/day | Missed / phantom edits |
|---:|---:|---:|---:|---:|---:|
| _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

## Docs

- [Behaviour spec](docs/spec.md)
- [Implementation plan](docs/implementation-plan.md)
- [How the board is read (flowchart)](docs/extraction.md)
- [Computer vision and synthetic boards](docs/vision.md) (pick the board corners by hand with `wbcal board select`)
- [Image filters tuned for Haiku](docs/image-filters.md) (`wbcal filters tune`)
- [Recording the technical demo video](docs/demo-video.md) (`wbcal demo`)
- [Tooling research](docs/research/tooling.md)
- [Architecture decisions](docs/adr/)
- [Working rules](CLAUDE.md) and [contributing](CONTRIBUTING.md)

## License

MIT. See [LICENSE](LICENSE).
