# Recording the technical demo video

The finished two-minute video, made from this material: <https://youtu.be/8EWYM9dkxX8>

`wbcal demo` collects everything the demo video needs in one guided run: camera takes of each
board edit, the change detector's debug video and chart, what was sent to Claude and what came
back, the reading drawn on the photo, the fast and strong tiers side by side, the calendar
before and after, and the guard, status and eval output. It files them by video segment and
writes a `README.md` index.

## Run it

On the Pi (or any machine with a camera, using `--source webcam`), from the repository:

```bash
uv run wbcal demo                 # guided: asks before each step that calls Claude or Google
uv run wbcal demo --offline -y    # rehearsal: camera, detector and evals only, no API calls
```

It stops the `wbcal` service while it needs the camera (asking first) and starts it again at
the end. Each take works the same way:

1. It tells you what to change on the board. Start your tripod camera and clap once.
2. Press Enter and stay out of view for the stable window plus 5 s (20 s on the `medium`
   sensitivity; the prompt says how long). The detector needs one still view of the board
   before the edit, or it only reports an `initial` read and never a `change`. Then make the
   edit and step away. The camera records for `--seconds` (90 by default).
3. The frames are replayed through `wbcal detect` (debug video, CSV, chart) and, after you
   confirm, through `wbcal run` against the real calendar with the same frames, so the board
   footage, detector output, Claude call and calendar change all come from one take.

| Take | What you do | Used in segments |
| --- | --- | --- |
| `01-add` | Write one new item on a future day | 3, 4, 6 (with a dry-run plan) |
| `02-change` | Change one item's time | 3, 4, 6 |
| `03-erase` | Erase one item | 3, 4, 6 |
| `04-messy` | Write two or three items in messy handwriting | 3, 4, 5, 6 |
| `05-occlude` | Stand in front of the board, write nothing | 3 |
| `06-wipe` | Erase most of the board (asked with default no) | 6, 7 |

Before the takes it can sync the calendar to the board once (`wbcal run --once`), so each take
shows a single change. If the messy take does not escalate on its own (most boards don't), it
offers to read the same photo once with each tier for the side-by-side (about $0.25).

A whole run costs about $2 of Claude calls. The index lists what the collected readings cost.

## Options

| Option | Use |
| --- | --- |
| `--out DIR` | Output folder (default `demo_materials/<date-time>/`, git-ignored) |
| `--source SPEC` | Camera for the takes, e.g. `webcam:0`; default `WBCAL_FRAME_SOURCE` |
| `--seconds N` | Length of each take |
| `--takes DIR` | Reprocess takes recorded earlier (a previous run's `takes/`) without filming |
| `--segment N` | Only this video segment (repeatable) |
| `--grid x,y,w,h` | Where the grid sits in the photo Claude read, as equal cells; only needed when the overlay can't find the board's ruled lines |
| `--offline` | Skip every step that calls Claude or Google |
| `-y`, `--yes` | Take the default answer to every question (the wipe take stays off) |

The replays use `.env.demo`, a git-ignored copy of `.env` with
`WBCAL_MIN_SECONDS_BETWEEN_CALLS=0` (a replay runs faster than real time) and
`WBCAL_SAVE_READINGS=true`.

## What it produces

```
demo_materials/<date-time>/
  README.md               index of every file, by segment, and the Claude spend
  01-architecture/        mermaid diagrams from the docs, ADR list, library versions
  02-board-finding/       camera photo, board outline (wbcal board show when corners or a crop
                          are set in .env, otherwise wbcal calibrate)
  03-change-detection/    per take: detector.mp4, detector.png, detector.csv, detect.txt; tune.txt
  04-extraction/          per reading: sent_to_claude.jpg, request.txt, reading.json, trace.json,
                          overlay.png (and overlay_fast.png when it escalated)
  05-escalation/          for the messy take: tiers_side_by_side.txt when it escalated, then the
                          same photo read once per escalation strategy (forced to escalate if
                          anything is tagged): extract_<strategy>.txt, overlay_<strategy>.png,
                          overlay_region_cells.png (cells re-read and the crop sent),
                          cost_by_strategy.png
  06-diff-sync/           per take: plan_dry_run.txt, run.txt, calendar_before/after, calendar_diff
  07-guards-evals/        mass-delete run, status, report, eval report, eval replay, simulations
  takes/                  raw camera frames of every take
```

## The tools it uses

Each is a normal command you can also run by hand.

| Command | Output |
| --- | --- |
| `wbcal detect --source <take> --out v.mp4 --panel-height 540 --csv d.csv --plot d.png` | Debug video at a chosen panel size, one CSV row per frame, a chart of changed area against the read threshold with each read marked |
| `WBCAL_SAVE_READINGS=true` (live run) or `wbcal extract <photo> --save DIR` | A reading trace per photo in `data/runtime/readings/`: the request (model, effort, prompt version and digest, the date context after the cached prefix), every call's stop reason, tokens and cost, the reading used, and the fast reading it replaced. Deleted with the photos after `WBCAL_KEEP_IMAGES_DAYS`. |
| `wbcal extract <photo> --show-tiers` | Fast and escalated readings in two columns with their costs and the escalation reason |
| `wbcal extract <photo> --mode tiered-region --escalate-above 0 --save DIR` | Force one escalation strategy on one photo (`tiered-model`, `tiered-effort`, `tiered-region`); `--escalate-above 0` escalates if anything is tagged |
| `wbcal extract <image> --as-read ...` | The photo is an image Claude already read (`data/runtime/images/`): send it as it is, without applying the board corners and filters again |
| `wbcal overlay <photo> <trace or reading.json> --out o.png [--grid x,y,w,h] [--fast]` | The grid, each cell's resolved date and each event drawn on the photo, coloured clear, `[?]`, `[!]` or not synced |
| `wbcal overlay <photo> <region trace> --out o.png --region` | The cells a region escalation re-read (magenta), the crop box it sent (dashed), and the crop enlarged in a side panel |
| `wbcal plot-cost <trace>... --out c.png` | One bar per reading: dollars split into cache read, cache write, input and output tokens |
| `wbcal eval ... --plots DIR` | Charts of the run: cost per board vs F1 with the frontier, each escalated board better / same / worse per strategy, and the token split of one escalation per strategy (the `eval-live` workflow uploads them) |
| `wbcal run --source <folder> --interval 0.5` | Replay recorded frames at the camera's frame rate |

The overlay places items by grid cell, not by pixel (the contract has no pixel positions), so
it is an illustration of what Claude read. It finds the board's ruled lines and draws each cell
on them, so a weekday header, a month-label strip or rows of slightly different heights still
line up; its output line says where it found the grid. When no ruled lines are found (a board
drawn without lines, heavy glare) it falls back to equal cells over the whole photo: pass
`--grid x,y,w,h` then.
