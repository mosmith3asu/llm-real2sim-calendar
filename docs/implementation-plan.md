# Implementation plan

This is the plan for building the whiteboard-to-Google-Calendar pipeline. The guiding rule:
**everything except the physical camera is built and tested on a laptop first.** The Raspberry
Pi only shows up in Phase 6, and by then it should be a deployment target, not a debugging
environment.

Decisions from the project owner (2026-12-07):
- The board can be in **any format**; Claude interprets the layout and aligns it to real dates.
  The extraction process is documented as a flowchart in [`extraction.md`](extraction.md).
- Events go to a **calendar the user specifies** (Mason's will be a new one).
- Writes are **fully automated**, with no approval step. Unreadable events become
  `[!] Unreadable Event`; uncertain ones become `[?] <Event Name>`.
- **No markers or modifications** to the board.
- CV change detection exists to **save API credits**, and its sensitivity is tunable.
- A second round of decisions (sync window, edit handling, time rules, two-tier models,
  $10/month budget, failure warnings, retention, Google only) is recorded in
  [`spec.md`](spec.md), which is the source of truth for behaviour.

## 1. The pipeline

```mermaid
flowchart LR
    CAM[FrameSource<br/>PiCamera / webcam / video / synthetic] --> DET[Change detector<br/>OpenCV, tunable sensitivity]
    DET -- stable change --> PRE[Preprocess<br/>find board, crop, hash]
    PRE --> EXT[Extractor<br/>Claude vision + structured output]
    EXT --> VAL[Validate + date-alignment check<br/>title tagging]
    VAL --> DIFF[Diff engine<br/>deterministic]
    DIFF --> GUARD{Mass-delete guard}
    GUARD -- normal --> APPLY[Apply via Calendar MCP server]
    GUARD -- suspicious --> WAIT[Wait for the next reading<br/>to confirm, then apply]
    WAIT --> APPLY
    APPLY --> CAL[(CalendarBackend<br/>Google / in-memory)]
    APPLY --> STATE[(Local state<br/>SQLite checkpoint + history)]
```

Each box is an interface with at least two implementations: a real one and a virtual one.

| Interface | Real | Virtual (for tests and simulation) |
|---|---|---|
| `FrameSource` | `PiCameraSource` (picamera2), `WebcamSource` (OpenCV) | `VideoFileSource`, `ImageSequenceSource`, `SyntheticSceneSource` |
| `ChangeDetector` | `DiffChangeDetector` | same code, fed virtual frames |
| `Extractor` | `ClaudeExtractor` | `RecordedExtractor` (replays fixtures), `GroundTruthExtractor` (returns a board's labelled truth) |
| `CalendarBackend` | `GoogleCalendarBackend` | `InMemoryCalendarBackend` |

## 2. Extraction and the contract

The full extraction process, the flowchart and the draft `WhiteboardReading` contract are in
[`extraction.md`](extraction.md). In short:

- Claude first describes the grid, then anchors each written day number to a real date (using
  month labels, number sequence and today's date), then reads events, including multi-day bars,
  sticky notes, printed labels and written times.
- Our code checks every anchor against the real calendar (the weekday of each date must match
  its column) and re-asks once with feedback if it doesn't.
- Our code, not the model, renders titles: `[!] Unreadable Event`, `[?] <title>`, or the plain
  title. Crossed-out items count as removed.

**Identity.** An event's stable key is `sha1(normalize(title) | start_date)`. A changed time or
end date with the same title and start date is an *update*; a fuzzy title match (`rapidfuzz`
ratio above a threshold) on the same start date is also an update, which matters when an
`[?]` read becomes a clear read later. Anything else is delete + create. Unreadable events are
keyed by date and board location.

**Ownership.** Events the app creates carry `extendedProperties.private.wbcal = "1"` and
`wbcal_key`. The diff only ever touches tagged events on the user's chosen calendar.

## 3. Change detection: saving API credits

Every Claude call costs money, so the detector's only job is to call Claude **once per real
edit** and never for anything else. It runs on the Pi's CPU at a few frames per second.

1. Take the darkest of the three colour channels (light markers such as orange or yellow are
   nearly white in plain grayscale), blur, and compare to the last frame that was *sent to
   Claude* (not the last frame).
2. Changed pixels = `absdiff` above `pixel_threshold`, cleaned with a morphological open, then
   grown by about 1% of the board width so a word counts by the area it covers, not by its
   thin strokes.
3. A change counts only if the changed area is above `min_changed_area` of the board **and**
   the scene has been still (low frame-to-frame motion) for `stable_seconds`. This ignores a
   person walking past or standing in front while writing; the board is read once they step
   away. A new, solid dark blob (someone standing still in front) also blocks the read.
4. Large uniform changes (lights on or off, sun moving) are normalized out by dividing each
   frame by a coarse estimate of the lighting; a global change with no local structure is
   ignored.
5. Hard limits after detection: `min_seconds_between_calls` and `max_calls_per_day`.

**Tunable sensitivity.** One setting, `WBCAL_SENSITIVITY`, picks a preset; any underlying value
can be overridden individually.

| Preset | `pixel_threshold` | `min_changed_area` | `stable_seconds` | Typical use |
|---|---|---|---|---|
| `low` | 30 | 0.20% of board | 30 | Busy room, fewer calls, may miss a digit or a very short word |
| `medium` (default) | 25 | 0.10% | 15 | A new word or sticky note triggers a read |
| `high` | 20 | 0.04% | 8 | Catches a single changed digit; more calls |

The Phase 2 values were measured with `wbcal tune` on the synthetic scenarios (see
[`vision.md`](vision.md) and ADR 0005); the first draft of this table (1.0% / 0.3% / 0.1%)
missed every edit at `low` and half of them at `medium`.

`wbcal tune --source recording.mp4` replays a recording at every preset and prints how many
Claude calls each would have made and which edits each would have missed, so the user can pick
a sensitivity from data before spending anything.

## 4. Virtual testing strategy

The whole loop can run with zero hardware and zero network:

1. **Real reference photo.** The sample board photo (two months, mixed markers, sticky notes,
   multi-day bars) with hand-labelled truth is the first eval case and the main regression test.
2. **Synthetic whiteboards.** `wbcal synth` renders boards in many formats (weekly, monthly,
   multi-month rolling grids, Monday- or Sunday-first, with or without headers) using
   handwriting fonts (OFL fonts such as Caveat, Indie Flower, Patrick Hand), random marker
   colours, sticky-note rectangles, multi-day bars, smudges, glare, blur and a perspective warp.
   Each writes `board.png` + `truth.json` and is deterministic from a seed.
3. **Synthetic scenes.** A scenario YAML is a timeline: _t=0 board A; t=10s a person
   (a dark blob) walks in front; t=20s board B (one event added); t=40s lights dim_.
   `SyntheticSceneSource` turns it into frames. This tests the change detector and its presets
   without a camera.
4. **Recorded and fake LLM.** `GroundTruthExtractor` returns the truth file, so pipeline tests
   don't depend on model accuracy. `RecordedExtractor` replays real Claude responses captured
   once, so prompt and parsing code are tested against real model output for free.
5. **Fake calendar.** `InMemoryCalendarBackend` implements the same interface, including
   `extendedProperties` and the "not owned" case. A contract-test suite runs against every
   backend so the fake can't drift from Google (Google runs it opt-in against a throwaway
   calendar).
6. **End-to-end simulation.** `wbcal simulate scenarios/add_edit_erase.yaml` runs the full graph:
   synthetic scene, detector, extractor (fake, recorded or live), diff, in-memory calendar, then
   asserts the final calendar equals the expected one. These run in CI.
7. **Laptop webcam or phone video.** `WebcamSource` or `VideoFileSource` runs the live loop on
   the real board before the Pi exists. That covers everything except picamera2 and the Pi's CPU.

## 5. Phases

Each phase ends in a PR with green CI and a short demo note in the PR description.

### Phase 0: Repository foundations
- `pyproject.toml` with `uv`, `src/wbcal/` layout, Python 3.12+ (3.13 is what current
  Raspberry Pi OS ships).
- ruff, mypy (strict on `src/`), pytest, pre-commit (ruff, mypy, `detect-secrets`, large files).
- GitHub Actions: lint, typecheck, unit tests on 3.12 and 3.13.
- `Settings` class (pydantic-settings) and `.env.example`.
- Typer CLI skeleton with `wbcal --version` and `wbcal doctor` (checks Python, config, creds).
- **Done when:** `uv sync && uv run pytest` passes on a fresh clone; CI is green.

### Phase 1: Contract, title rules and diff engine (no network, no images)
- `contract.py`, validation, the date-alignment check, title rendering (`[!]`, `[?]`), stable keys.
- `CalendarBackend` protocol and `InMemoryCalendarBackend`.
- Diff engine: `plan_changes(reading, existing_events, last_written) -> ChangePlan` and
  `apply(plan, backend)`, implementing spec S1-S5 (sync window, user edits win until the board
  changes, owned events only).
- Time rules R4-R7 (AM/PM rule, default duration, all-day, multi-day spans).
- Property tests (hypothesis): apply(diff(A,B)) on A gives B; re-applying is a no-op; untagged
  events are never touched; an `[?]` event that later reads clearly is updated, not duplicated.
- Mass-delete guard: a reading that would delete more than `WBCAL_CONFIRM_DELETES_ABOVE`
  (default 5) events, or an empty reading over a non-empty calendar, is held until the next
  reading confirms it. Fully automatic; it protects against a blurred or blocked photo wiping
  the calendar.
- Unit tests for the alignment check using the sample board's anchors (e.g. 1 Nov 2026 is a
  Sunday; the row after 30 Nov starts 1 Dec; 1 Jan resolves to 2027).
- **Done when:** diff engine and title rules have ~100% branch coverage.

### Phase 2: Synthetic data and computer vision
- `wbcal synth` generator plus ~50 seeded boards in varied formats checked in, with truth.
- Board-region detection (largest bright quadrilateral) with `wbcal calibrate` as a manual
  fallback; no markers.
- `ChangeDetector` with sensitivity presets and overrides; `wbcal tune`.
- `SyntheticSceneSource`, `VideoFileSource`, `ImageSequenceSource`.
- Tests: at each preset, the detector fires exactly once per edit in each scenario and never for
  a passer-by or lighting change; `low` is allowed to miss the "single digit" scenario, `high`
  is not.
- **Done when:** scenario tests pass and `wbcal detect --source video.mp4` shows the board crop,
  change mask and the decision for each frame.

### Phase 3: Claude extraction and evals
- Two-tier `ClaudeExtractor` (Haiku first, Opus on escalation, spec M1-M3) following
  [`extraction.md`](extraction.md): `messages.parse` with
  `WhiteboardReading`, cached system prompt and examples, explicit effort, refusal and
  `max_tokens` handling, one feedback retry on alignment failure, image-hash cache, usage and
  cost logging.
- `RecordedExtractor` and fixture recording.
- **Eval harness** (`wbcal eval`) over the sample photo, more real photos as they're added, and
  the synthetic set. Reports event precision, recall and F1 (matched by key), date accuracy,
  title similarity, how often `[?]` and `[!]` were used and whether they were deserved
  (calibration), read-to-read agreement, latency and cost per board. Results go to
  `docs/evals/<date>-<model>-<prompt>.md`. Supports Message Batches for cheap full runs.
- Budget tracking from `usage` with the monthly cap (spec C4).
- Eval reports accuracy and cost for Haiku alone, Opus alone and the two-tier setup, plus the
  escalation rate; tune `WBCAL_ESCALATE_UNCERTAIN_RATIO` with data.
- **Done when:** a committed eval report justifies the tiers, thresholds and prompt, the sample
  board's dates are 100% correct, and CI runs against recorded fixtures only.

### Phase 4: Orchestration (LangGraph) and the MCP server
- LangGraph `StateGraph` with the nodes from section 1: a conditional edge for the alignment
  retry, another for the mass-delete guard, and a SQLite checkpointer so a power cut on the Pi
  resumes cleanly.
- `wbcal-calendar-mcp` server (official `mcp` SDK) over `CalendarBackend`, tested with the
  in-memory `Client`. The graph's apply node uses it through `langchain-mcp-adapters`.
- Optional LangSmith or OpenTelemetry tracing behind an env flag.
- `wbcal simulate` end-to-end scenarios in CI (synthetic scene, recorded extractor, in-memory
  calendar).
- **Done when:** add, edit, erase, unreadable, uncertain-then-clear, mass-delete, month
  roll-over (erased dates kept), user-edit-in-Google and escalation scenarios pass end to end.
- **Built (2026-12-08, ADR 0007):** `wbcal.pipeline` (graph, JSON-only checkpoint state,
  `SqliteSaver`, LangSmith behind `LANGSMITH_TRACING`), `wbcal-calendar-mcp` (owned-only tools,
  `preview_sync`), `McpCalendarBackend` over `langchain-mcp-adapters`, and `wbcal simulate`
  with step scenarios in `tests/data/simulations/` plus two scene scenarios that start from
  synthetic camera frames. The alignment retry and uncertain-ratio escalation stay in
  `ClaudeExtractor`; the graph's conditional edges are extraction failure, guard-triggered
  escalation (M2) and the guard hold. Simulations script Claude's answers from the board's truth
  (scene frames are new images, so there are no recordings for them).

### Phase 5: Google Calendar for real
- `GoogleCalendarBackend` with `extendedProperties` tagging, timezone from config, all-day and
  multi-day events, `tenacity` backoff on 429 and 5xx.
- Target calendar chosen by the user ([setup guide](setup/google-calendar.md#5-choose-the-target-calendar)):
  `wbcal calendars create "<name>"` (least-privilege scope) or `wbcal calendars use "<name>"`
  for an existing one.
- `wbcal auth google` (loopback OAuth, with headless instructions).
- Backend contract tests against an in-process fake of the Calendar API (ADR 0008; replaces the
  vcrpy cassettes first planned), plus an opt-in `live_google` run against a throwaway calendar.
- `wbcal init` (guided setup), `wbcal status`, `wbcal doctor --online`.
- `wbcal run --dry-run` prints the plan without writing, for first-time setup and debugging.
- The `[!] Whiteboard sync is down` warning event (spec O1), the daily scheduled read (C2) and
  30-day photo retention (O2).
- **Done when:** the laptop with `WebcamSource` (or a phone video) and a live extractor keeps a
  real test calendar in sync across a scripted set of board edits.

### Phase 6: Raspberry Pi deployment
- `PiCameraSource` (picamera2 from apt; venv created with `--system-site-packages`).
- `scripts/install-pi.sh`: apt deps, `uv sync`, systemd unit with restart, journald logging,
  heartbeat file.
- Multi-arch Docker image (amd64 + arm64) as an alternative to the systemd install.
- Rollout: Pi + in-memory calendar for a day (check call count and detections), then live.
- Measure on the Pi: detector FPS and CPU, memory, Claude calls per day, cost per day.
- **Done when:** a week of unattended running with no missed or phantom edits, with the numbers
  in the README.
- Built as planned ([ADR 0009](adr/0009-raspberry-pi-deployment.md)), plus: `wbcal capture`
  (photos and recordings from the Pi camera for `calibrate` and `tune`), `wbcal health` (heartbeat
  check, Docker `HEALTHCHECK`), `wbcal report` (the per-day numbers), a systemd watchdog, and a
  throwaway state for the in-memory calendar so the soak can't affect the live run.

### Phase 7: Polish for the portfolio
- README with a GIF of the board changing and the calendar updating, architecture diagram,
  eval table, cost per day, and "design decisions" linking the ADRs.
- Tag `v1.0.0`, GitHub release, [changelog](../CHANGELOG.md).
- **Built (2026-12-22):** README with the demo video, figures and eval results. Still open from
  Phase 6: the numbers from a week of unattended running.

## 6. Safety rails (every phase)

- Never touch events without the `wbcal` tag, and only on the configured calendar.
- Never act on a frame taken while the scene was still moving (someone in front of the board).
- Mass deletes and empty readings need a second, agreeing reading before they are applied.
- Keep a local history of readings and applied plans (`wbcal status`, `wbcal report --readings`).
  Reverting a run from that history was planned but not built.
- `min_seconds_between_calls` and `max_calls_per_day` cap spend no matter what the detector does.
