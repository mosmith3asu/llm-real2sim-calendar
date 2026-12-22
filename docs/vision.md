# Computer vision: board finding, change detection and synthetic data

Phase 2 of the [implementation plan](implementation-plan.md). Everything here runs offline
and free; nothing calls Claude or Google.

## Commands

```bash
uv run wbcal synth --out /tmp/boards --count 10                 # seeded board photos + truth.json
uv run wbcal calibrate photo.jpg --out preview.jpg              # find the board, suggest a crop
uv run wbcal board select [photo.jpg]                           # click the board's corners by hand
uv run wbcal scene tests/data/scenarios/add_event.yaml --out scene.mp4
uv run wbcal detect --source scene.mp4 --out debug.mp4          # decision for every frame
uv run wbcal tune --source tests/data/scenarios/two_edits.yaml  # calls vs. misses per preset
```

Image filters applied to the photo before Claude reads it (off until tuned, which calls
Claude) have their own page: [image-filters.md](image-filters.md).

`--source` takes a video file, a folder of photos (`--interval` seconds apart), a scenario
`.yaml`, `webcam[:N]` (also `webcam:/dev/...`, see
[Raspberry Pi setup](setup/raspberry-pi.md)), or `picamera[:N]`.

`wbcal detect` prints one line per frame (`--changes-only` for fewer) and, with `--out`, writes
a debug video with three panels: the frame with the board outlined, the rectified board crop,
and the change mask in red, plus the verdict (`--panel-height` sets the panel size). `--csv`
writes every frame's numbers and `--plot` a chart of changed area against the read threshold,
with each read marked.

```
      t=   76.0s  settling   changed= 0.28%  motion= 0.00%  occluded= 0.00%  still=  0.5s
READ  t=   90.5s  change     changed= 0.28%  motion= 0.00%  occluded= 0.00%  still= 15.0s
```

## Finding the board

No markers or stickers (CLAUDE.md rule 6). The board is the largest bright quadrilateral:
Otsu threshold, a morphological close wide enough to bridge grid lines and writing, the largest
contour, then a four-corner approximation. It finds all 50 synthetic boards (IoU at least 0.88
with the true corners).

When the wall is as bright as the board, the bright blob runs off the photo's edges. Cropping
to it could cut writing off, so detection gives up and the **whole frame** is used instead. The
sample photo in `tests/data/real/` is like this (white board on a white wall). To crop anyway,
pick the corners by hand (below), or set an axis-aligned `WBCAL_BOARD_CROP=x,y,w,h` and check it
with `wbcal calibrate photo.jpg --crop x,y,w,h --out preview.jpg`.

### Picking the corners by hand

When automatic finding outlines the wrong thing (or gives up), click the calendar's four corners
once and every later read uses them:

```bash
wbcal board select              # takes a photo with the configured camera (rotated as mounted)
wbcal board select board.jpg    # or use a photo, e.g. from `wbcal capture board.jpg`
```

The command serves a small page and prints its URL, such as `http://192.168.1.20:8765/Xy.../`.
Open it in a browser on any computer on the same network, click the four corners in any order
(drag a dot to adjust it; a magnifier follows the pointer), and press **Save corners**. The
outline starts from the saved corners, or from automatic finding if it found something.

- **Headless Pi over SSH.** The page is how the Pi is reached without a display. If your laptop
  can't reach the Pi's address directly, forward the port: `ssh -L 8765:localhost:8765 pi@raspberrypi`
  and open `http://localhost:8765/<token>/`. `--host 127.0.0.1` keeps the page off the network.
- **No browser at all.** Read the corners off the photo in any image viewer and pass them in
  pixels, top-left, top-right, bottom-right, bottom-left:
  `wbcal board select board.jpg --corners 120,80,1650,95,1600,1010,140,1000`.
- **The camera is busy.** The running service holds the camera, so either pass a photo or stop
  the service first (`sudo systemctl stop wbcal`).

Outline the **whole calendar**, including the month names and any header row, since Claude
needs them to place dates. The command saves `WBCAL_BOARD_CORNERS` in `.env` (eight fractions of
the frame, so a later change of `WBCAL_CAMERA_SIZE` keeps them valid) and writes
`<state dir>/board_preview.jpg`: the photo with the outline beside the straightened crop that
Claude will read. Restart the service (`sudo systemctl restart wbcal`) to pick the corners up.

From then on the hand-picked corners replace automatic finding everywhere: the change
detector's region in `wbcal run`, the perspective warp before each Claude read, and `detect`,
`tune`, `extract`, `run --once` and `filters`. They win over `WBCAL_BOARD_CROP`. Until
`board select` is run the setting is blank and nothing changes. `wbcal board show [photo.jpg]`
says which region is in use and writes the check image; `wbcal board clear` goes back to
automatic finding. If the camera or board moves, run `board select` again.

## Change detection

See section 3 of the plan and [ADR 0005](adr/0005-change-detection-measure.md). Each frame gets
one of these verdicts:

| Verdict | Meaning |
|---|---|
| `initial` | First stable frame: read the board once at start-up. |
| `change` | Still for `stable_seconds` and the changed area is at least `min_changed_area`: read. |
| `motion` | Something moved since the last frame; the stillness timer restarts. |
| `occluded` | A new solid dark blob (someone standing still in front) covers the board. |
| `settling` | Still, but not for long enough yet. |
| `no_change` | Still, and nothing (or too little) changed since the last read. |

Measured on the scenarios: a new word or short event covers about 0.3-0.5% of the board, a
sticky note 0.6%, erasing a short event 0.3-0.4%, a single digit 0.08%; noise, people and
lighting leave 0%.

A camera that refocuses after someone steps away moves the picture by a pixel or two, enough to
light up every grid line. So when a still frame looks changed, the last-read frame is first lined
up with it ([ADR 0013](adr/0013-align-before-comparing.md)). On a recorded take of one sticky note
going up, the changed area drops from 15.3% to 0.6%: just the note. Shifts over 1% of the board
width are not corrected; if the camera or board moves that far, run `board select` again.

The detector works on a copy warped to 640 px wide. Claude gets the same region cut from the
camera frame at full resolution (`ChangeDetector.full_board`), capped at 1568 px by
`prepare_image`.

## Grid lines for overlays

`wbcal overlay` draws a reading's cells on the photo Claude read. The reading places items by
cell, not pixel, so `wbcal.vision.gridlines.find_grid_lines` looks for the ruled lines: dark ink
against the local background, long straight runs kept by a morphological open (handwriting
drops out), and a profile of how much of each pixel row and column is ruled line. Knowing the
reading's rows and columns, it picks the evenly spaced set of lines that lands on the most
peaks, so a weekday header band or a month-label strip is not taken for a cell, then snaps each
line to its peak. A missing outer line (a border at the photo edge) is extrapolated. It finds the
grid on all 50 checked-in synthetic photos after the corner warp. With too few lines it returns
`None` and the overlay uses equal cells (or `--grid`). Only drawings use it; nothing that
reaches the calendar does.

## Synthetic boards

`wbcal synth` draws a board from a seed: monthly, rolling multi-month, one- or two-week grids,
Sunday- or Monday-first, with or without headers and month labels; events in three OFL
handwriting fonts and nine marker colours; sticky notes; multi-day bars; boxed and crossed-out
items; times; printed holiday labels; unreadable scribbles; doodles and faint erased writing.
The surface is then put in a photo with a frame, a wall, perspective, glare, a lighting
gradient, blur and noise. `truth.json` holds the corners and the `WhiteboardReading` a perfect
reader would return, which also passes our own date-alignment check. 50 boards are checked in
under `tests/data/synthetic/`.

## Scenarios

A scenario YAML (see `tests/data/scenarios/`) is a timeline in front of one synthetic board:

```yaml
name: add_event
board_seed: 3
duration: 200
events:
  - {at: 40, walk: {seconds: 4}}                                       # passer-by
  - {at: 60, write: {seconds: 12, edit: {add: text, text: "Dentist"}}}  # one real edit
  - {at: 130, lights: {level: 0.6, seconds: 2}}                        # lights dim
```

`write` edits are `{add: text|sticky|mark, text: ...}` or `{erase: N}` (the Nth event still on
the board); without an edit someone just stands there (`still: true` for not moving at all).
`lights` takes a `level` and an optional left-to-right `gradient` (sun). `may_miss` lists
presets allowed to miss the scenario's edits. The scenario tests run every preset over every
scenario and require exactly one read per edit and none for anything else.
