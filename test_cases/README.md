# Test cases

Real board photos with ground truth confirmed by the person who wrote the board. They are the
reference for accuracy: `wbcal eval-grid` (model x effort matrices), `wbcal filters tune
--test-case` (choose image filters for accuracy) and `wbcal eval --dataset test_cases`.

| Case | Board | Labelled events |
|---|---|---|
| `test_case_1` | Rolling Sunday-first grid, 1 Nov 2026 to 9 Jan 2027, Pi USB webcam photo (upright) | 32 (29 scored; 3 printed holiday labels are skipped by rule R8) |

## Format

Each case is a folder with one photo and its truth, in the same format as
`tests/data/real/*.truth.yaml`:

```
test_cases/test_case_1/
  test_case_1.jpg          # the photo, EXIF-free, as Claude would get it
  test_case_1.truth.yaml   # the events a perfect reading would produce
```

```yaml
first_date: 2026-11-01     # first and last date shown on the board (the expected anchors)
last_date: 2027-01-09
today: 2026-12-18          # the "today" sent with the image (sets the year)
events:
  - {date: 2026-11-06, title: "Scott Bday", start_time: "19:00"}         # end = start + 60 min
  - {date: 2026-11-14, end_date: 2026-11-15, title: "Josh Wedding"}      # multi-day bar
  - {date: 2026-11-11, title: "Veteran's Day", holiday_label: true}       # printed label (R8)
```

Times are 24-hour; a written time without an end gets the default 60-minute duration. Titles
are written as on the board, spelling mistakes included.

## How an event counts as correct

The same matcher as every eval (`src/wbcal/evals/metrics.py`): a read event matches a truth
event when the **start date is the same** and the **titles are close enough**. Titles are
compared after removing case, accents, punctuation and the `[?]` tag, with a rapidfuzz ratio of
at least 60 out of 100, so "Thanksgiving" matches "Thanks Giving" and "Rehearsal" matches
"Rehersal". Each event matches at most once. Accuracy is the event F1: missed events and extra
events both count against it. Times, multi-day spans and tags are scored separately in the
detailed report.

## Adding a case

1. Make sure the photo has no EXIF data (location!) and only text you are happy to publish:
   this repository is public.
2. Add `test_cases/test_case_N/test_case_N.jpg` and `test_case_N.truth.yaml`.
3. Check it loads: `uv run wbcal eval-grid --case test_cases/test_case_N` (replays; it will
   say which recordings are missing).
