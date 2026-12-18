# Image filters: helping Haiku read your board

Every board photo goes through the same preparation before Claude sees it (crop, resize,
JPEG; [extraction step 1](extraction.md#1-preprocess-code)). This page covers an optional extra
step in that preparation: **image filters** that clean the photo up so the fast tier (Haiku)
reads more of the writing with confidence, and so creates fewer `[?] <title>` and
`[!] Unreadable Event` entries in your calendar. See [ADR 0010](adr/0010-image-filters.md) for
why it works this way.

- **All filters are off by default.** Until you tune them, the image sent to Claude is exactly
  what it always was: same bytes, same hash, so recorded eval fixtures still replay.
- **`wbcal filters tune`** tries filter settings on a few photos from your camera, reading each
  with Haiku only, and keeps the settings with the fewest tagged events. It shows the cost per
  query first and asks how many queries it may spend.
- **The result is a file** (`WBCAL_IMAGE_FILTERS_FILE`, default
  `data/runtime/image_filters.json`). When it exists, its filters are applied to every image
  sent to Claude: by the live loop (`wbcal run`), `wbcal run --once`, and `wbcal extract`.

## The filters

They run on the working-size image (after crop and resize), always in this order. Colour is
never removed, because a different marker colour is a separate event (spec R3).

| Filter | Setting (off) | What it does | Helps with |
|---|---|---|---|
| `denoise` | strength 0-100 (0) | Edge-preserving bilateral smoothing | Grainy photos in dim light |
| `flatten_background` | % of the long edge, 0-20 (0) | Estimates the bare board behind the writing (a grey closing larger than a stroke, then a blur) and divides it out | Glare, shadows, light falling off across the board |
| `white_balance` | on/off (off) | Makes the brightest fifth of the image (the bare board) neutral | A yellow or blue cast that makes marker colours look alike |
| `clahe` | clip limit 0-10 (0) | Local contrast on the lightness channel only | Faint or low-contrast writing |
| `gamma` | 0.3-3 (1) | Above 1 darkens mid-tones | Thin, light strokes |
| `saturation` | 0-3 (1) | Scales colour saturation | Marker colours that are hard to tell apart |
| `sharpen` | unsharp amount 0-3 (0) | Unsharp mask (sigma 1.5 px) | Slightly soft focus |

The code is in `src/wbcal/vision/filters.py`.

## Tuning

Take 3-5 photos of the board with the camera in its real position, ideally at different times
of day (on the Pi, set `WBCAL_CAMERA_ROTATE` first so the photos come out upright):

```bash
wbcal capture photos/morning.jpg      # repeat later for evening.jpg etc.
wbcal filters tune photos/
```

The command prints the model it tunes for and an estimated cost per Claude query, then asks
for the maximum number of queries to spend:

```
Tuning image filters for the fast tier only: claude-haiku-5-5.
Estimated cost per Claude query: $0.0024, from the average of 51 recorded eval reads.
Each filter setting is read on all 3 photo(s), one query each (a date re-ask can add one more per photo).
One full search pass is about 33 queries (~$0.08). Monthly budget left: $9.41.
Max number of Claude queries to use for tuning (0 cancels): 40
Using up to 40 queries (at most ~$0.10).
    1. none (image sent as captured)                    tagged   4 of  27 events, $0.0071  <- best so far
    2. flatten_background=4                             tagged   2 of  27 events, $0.0070  <- best so far
    ...
```

The estimate is the average standard-price cost of earlier Haiku calls in this machine's
budget ledger (your camera, your board). With no earlier calls it uses the recorded eval reads
in `tests/data/recorded/` (run from the repository folder), or else a deliberately high token
guess. `--max-queries N` skips the question (for scripts); `0` cancels without spending.

When it finishes, it saves the best settings and how it found them, and every later Claude
read uses them. If no filter beat the plain photo, the saved file has every filter off.

### What it optimises

- **Fast tier only.** Tuning reads with Haiku in fast-only mode and never escalates to Opus,
  however many items come back tagged. (In live use the escalation rule is unchanged, and an
  escalated Opus read sees the same filtered image, since the image is prepared once per
  reading.)
- **Objective:** the total number of events tagged `[?]` or `[!]` over the photos, after the
  normal item rules (`wbcal.rules`), so exactly what would land in the calendar.
- **Guards**, so a filter can't win by hiding writing: every photo must still be read, no more
  photos may fail the date-alignment check than without filters, and at least
  `--min-event-ratio` (default 90%) of the events read without filters must still be there.
- **Noise:** a setting must remove at least `--min-gain` tags (default 1) to replace the best
  so far. Ties go to the setting with more events, then the one with fewer filters.
- **Search:** greedy, one filter at a time, starting from all off. Each setting in
  `SEARCH_SPACE` (`src/wbcal/extract/filter_tuning.py`) is tried on top of the best so far.
  Passes repeat until a pass finds nothing better, no tags are left, or the budget is used.
- **Budget:** the number you enter is a hard cap on Claude calls (date re-asks included). A
  setting that the budget cut short is never chosen. Every call is also charged to the monthly
  budget ledger with purpose `tune`.

Readings are a little noisy, so a 1-tag difference on one photo is weak evidence. More photos
(and the default `--min-gain 1` across all of them) give a more reliable choice than more
passes on one photo.

### Tuning against a test case

A labelled test case (`test_cases/`, see its README) lets the search optimise for accuracy
instead of for fewer tags:

```bash
wbcal filters tune --test-case test_cases/test_case_1 --max-queries 40
```

Each candidate line then also shows the event F1 against the case's ground truth and how many
events were right and wrong. The objective becomes the fewest *errors* (missed plus extra
events, matched the same way as `wbcal eval`: same start date, title close enough). Ties go to
fewer tags, then fewer filters. The event-count guard is dropped (a filter that hides writing
already shows up as missed events); the read and date-alignment guards stay. The photo is read
the way `wbcal eval` reads it: no `WBCAL_BOARD_CROP` or `WBCAL_BOARD_CORNERS`, since those belong
to your camera, not to the test photo. `--test-case` is repeatable, and replaces the photo
arguments.

## Checking and changing the result

```bash
wbcal filters show                                     # active filters and the tuning summary
wbcal filters preview photos/morning.jpg --out f.jpg   # the exact image Claude would get (free)
wbcal extract photos/morning.jpg --mode fast           # one live read with the filters
wbcal extract photos/morning.jpg --mode fast --no-filters
```

To check the filters against labelled boards, run the eval with them. Filtered images are new
requests, so they must be recorded once (this costs money):

```bash
wbcal eval --filters data/runtime/image_filters.json --record --mode fast
```

To turn the filters off, delete the file (or point `WBCAL_IMAGE_FILTERS_FILE` at a file that
does not exist). To set a filter by hand, edit the `filters` section of the JSON; values are
checked when it loads, and a broken file stops `wbcal run` with a clear error instead of being
silently ignored.

Re-tune after you move the camera, change the lighting a lot, or change the prompt or model.
