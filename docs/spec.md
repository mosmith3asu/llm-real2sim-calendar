# Behaviour spec

These are the product rules agreed with the project owner on 2026-12-07. Code, tests and other
docs must follow them; changing one needs an update here in the same PR. Settings named here
live in `.env.example`.

## Sync semantics

| # | Rule |
|---|---|
| S1 | **Sync window = dates visible on the board.** Only dates anchored in the current reading are compared. Events on dates no longer on the board (erased to make room for new months) are frozen: never updated or deleted. An item whose start date is not one of the anchored dates is skipped. |
| S2 | **Deletes** happen only when an item is erased from a date that is still on the board. |
| S3 | **Your edits win until the board changes.** Each owned event records a fingerprint of the board item (title, `[?]`/`[!]` tag, date and time) it was last written from. While the item is unchanged on the board, the app leaves the event alone, whatever you changed in Google: title, time, description, or moving or deleting it. If the item itself changes on the board later, the board wins again and the event is rewritten (or re-created, if you had deleted it). |
| S4 | **Owned events only.** The app touches only events it created (`extendedProperties.private.wbcal = "1"`) on the configured calendar. |
| S5 | **Mass-delete guard.** A plan that deletes more than `WBCAL_CONFIRM_DELETES_ABOVE` (5) events, or an empty reading over a calendar with owned events in the window, waits for a second agreeing reading. The live loop takes that second reading itself, from a fresh camera frame once the pacing limit (C3) allows, rather than waiting for the next edit. |

## Reading rules (how board marks become events)

| # | Rule |
|---|---|
| R1 | **Unreadable** item: event titled `[!] Unreadable Event` on its date (and at its time, if a time is readable). |
| R2 | **Uncertain** item (`legibility == uncertain` or `confidence < WBCAL_UNCERTAIN_BELOW`, or its date failed the alignment check): title `[?] <title>`. |
| R3 | **Different marker colour = different event**, even in the same cell. Text in one colour and a time in another are two events. |
| R4 | **Times without AM/PM** use a fixed rule in code, not Claude's judgement, and are not tagged `[?]`: 1:00-6:59 is PM, 7:00-11:59 is AM, 12:xx is noon/afternoon. An end time without AM/PM is the first matching clock time after the start ("6-8" is 6 PM to 8 PM). A time code cannot read makes the item all-day and `[?]`. |
| R5 | **Start time only**: the event lasts `WBCAL_DEFAULT_DURATION_MINUTES` (60). |
| R6 | **No time**: all-day event. |
| R7 | **Multi-day bar or arrow**: one all-day event spanning the covered dates. Any times written in the same colour go in the event description. |
| R8 | **Printed holiday labels** (pre-printed or decal text such as "Veteran's Day") are skipped unless `WBCAL_INCLUDE_HOLIDAY_LABELS=true`. |
| R9 | **To-dos and sticky notes** are ordinary events (R5/R6 apply). No Google Tasks. |
| R10 | **Crossed-out** items count as removed. Doodles and decorations are never events. |
| R11 | The event description always records raw text, medium (e.g. "orange sticky note"), confidence, model used and run ID. |

## When Claude is called

| # | Rule |
|---|---|
| C1 | On a stable change from the detector (sensitivity `WBCAL_SENSITIVITY`). |
| C2 | Once a day at `WBCAL_DAILY_READ_TIME` (12:00 local) even without a detected change. Blank disables. The image-hash cache skips the call if the board is unchanged. |
| C3 | Never more than one **reading** per `WBCAL_MIN_SECONDS_BETWEEN_CALLS`, and no new reading once `WBCAL_MAX_CALLS_PER_DAY` calls were made today. The calls inside one reading (the alignment re-ask and the strong-tier re-read, M2) are not spaced out. A change seen during the gap is read when the gap ends, from the newest still frame. A reading that fails is tried at most 3 times in all, then dropped until the next change or daily read. |
| C4 | **Monthly budget** `WBCAL_MONTHLY_BUDGET_USD` (10). Cost is computed from each response's `usage` and a pricing table in config. At the cap, no more calls until the next calendar month, and the warning event (O1) is shown. |

## Models

| # | Rule |
|---|---|
| M1 | **Two tiers.** Read first with `WBCAL_MODEL_FAST` (`claude-haiku-5-5`). |
| M2 | **Escalate** to `WBCAL_MODEL_STRONG` (`claude-opus-5-5`) if any of: the date-alignment check fails; more than `WBCAL_ESCALATE_UNCERTAIN_RATIO` (0.2) of items are `[?]` or `[!]`; or the resulting plan trips the mass-delete guard (S5). The strong model's reading is then used in full. This is the default `WBCAL_ESCALATION_STRATEGY=model`; the opt-in `effort` and `region` strategies, kept for evals, are in [escalation.md](escalation.md). |
| M3 | Escalations are logged and counted in the eval report, so the threshold is tuned with data. |

## Operations

| # | Rule |
|---|---|
| O1 | **Failure warning in the calendar.** On a persistent failure the app creates an all-day `[!] Whiteboard sync is down` event for today in the target calendar, with the reason in the description, and deletes it once a reading succeeds again. Persistent means 3 failures in a row (failed readings, Google errors, failed attempts to open the camera), or straight away when the monthly budget is reached. During a long outage the event moves to the current day. It is tagged `wbcal = "status"`, not `"1"`, so syncing never treats it as a board item. If Google itself is unreachable, the reason goes to logs and `wbcal status`. |
| O2 | **Retention.** Board photos and readings are kept for `WBCAL_KEEP_IMAGES_DAYS` (30), then deleted automatically (checked once a day). The pipeline's checkpoints, which also hold readings, are cut to the newest 20, which carry the state the next reading needs. History of applied plans is kept as text. |
| O3 | **Calendar backend.** Google Calendar only in v1. Other backends implement `CalendarBackend`; contributions welcome. |
| O4 | **Target calendar.** The user picks it: a new calendar made by `wbcal calendars create` (default scope), or an existing calendar they own via `wbcal calendars use` (scope mode `owned`). The app's memory of what it wrote (S3) is kept per calendar, so switching calendars syncs the whole board to the new one and leaves the old one as it is. |
