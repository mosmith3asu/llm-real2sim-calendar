# How the whiteboard is read

This page documents the extraction process from a board photo to a list of calendar events.
The process works on **any hand-drawn calendar layout** (weekly, monthly, several months on one
board, rolling grids that cross into a new year) with **no markers or changes to the board**.
Claude does the interpretation; our code makes every step repeatable and checks Claude's date
alignment against the real calendar. The product rules referenced below (R1, M2, ...) are in
[`spec.md`](spec.md).

The reference board for this design is the sample photo described in
[`tests/data/real/README.md`](../tests/data/real/README.md): a rolling Sunday-first grid from
1 November to 9 January, labelled "NOVEMBER" and "DECEMBER" down the side, with marker writing in
several colours, sticky notes, printed holiday labels, multi-day bars, times written in
different styles, and boxed or decorated items.

## Flowchart

```mermaid
flowchart TD
    A[Changed frame from the change detector] --> B[Preprocess<br/>fix orientation, crop to the board region<br/>resize to the API image limit<br/>tuned image filters, if any]
    B --> C{Same image hash<br/>as a previous read?}
    C -- yes --> R[Reuse cached reading<br/>no API call]
    C -- no --> B2{Monthly budget<br/>or call limits reached?}
    B2 -- yes --> W[Show '[!] Whiteboard sync is down'<br/>skip this read]
    B2 -- no --> D[Build request<br/>cached system prompt + examples<br/>then today's date, timezone, image]
    D --> E[Claude call, fast tier: Haiku 5.5<br/>structured output: WhiteboardReading]
    E --> F{stop_reason}
    F -- refusal or max_tokens --> X[Log, keep the previous reading,<br/>retry on the next change]
    F -- end_turn --> G[Pydantic validation]
    G --> H[Date-alignment check in code<br/>every anchored day number must fall on<br/>the weekday of its column]
    H -- fails --> I{First failure?}
    I -- yes --> D2[Re-ask once with the<br/>specific mismatches as feedback] --> E
    I -- no --> J[Mark every item in the misaligned<br/>region as uncertain]
    H -- passes --> K[Item rules in code]
    J --> K
    K --> L[Title rendering<br/>unreadable: '[!] Unreadable Event'<br/>uncertain: '[?] title'<br/>crossed out and holiday labels: dropped]
    L --> Q{Escalate? fast tier only<br/>alignment failed, over 20% tagged,<br/>or plan trips mass-delete guard}
    Q -- yes --> E2[Re-read with strong tier: Opus 5.5<br/>its reading replaces the fast one<br/>other strategies: escalation.md] --> F
    Q -- no --> M[WhiteboardReading ready for the diff engine]
    R --> M
```

## The steps in detail

### 1. Preprocess (code)
- Apply EXIF orientation, then crop to the board region. The region is found automatically as the
  largest bright quadrilateral in the frame (the whiteboard). If auto-detection struggles in
  your room, click the board's four corners once with `wbcal board select` (or set a fixed
  crop with `wbcal calibrate`); those then replace detection. No markers.
- Resize so the long edge fits the API's image limit. Keep colour: colour is information
  (different people often use different markers).
- Apply the tuned image filters, if any (glare flattening, white balance, local contrast,
  sharpening...). All are off until `wbcal filters tune` picks settings for this camera with the
  fast tier; see [image-filters.md](image-filters.md).
- Hash the prepared image (SHA-256). If it matches a recent read, reuse that reading and skip
  the API. (An exact hash, not a perceptual one, so a one-digit edit is never skipped; see
  ADR 0006.)

### 2. The Claude request (cached prefix first)
The request is laid out so the first part is byte-identical on every call and gets prompt-cached:

1. **System prompt** `src/wbcal/prompts/extract_v1.md` (versioned) with the reading procedure
   below and the title rules.
2. **Worked examples**: one or two labelled boards in the same format as the output.
3. **Variable part, after the cache breakpoint:** today's date, the configured timezone, and the
   board image.

Settings are fixed per prompt version (model, effort, `max_tokens`) and logged with every read,
so a reading can always be reproduced. The call is streamed; `stop_reason` is checked before the
text is parsed into a `WhiteboardReading`, and every call's `usage` is charged to the budget
ledger (ADR 0006).

### 3. The reading procedure (what the prompt tells Claude to do, in order)

The output schema puts these fields in this order, so the model has to establish the layout
before it reads any event:

1. **Layout.** Describe the grid: how many columns and rows, the weekday each column represents
   (from headers, or inferred), and any month labels and where they apply.
2. **Date anchors.** For each cell that has a written day number, give its row, column, the
   number, and the resolved ISO date. Choose the month and year using the month labels, the
   sequence of numbers (a "1" after "30" or "31" starts a new month), and today's date: pick
   the year that puts the board's range closest to today. Days past December roll into the next
   year.
3. **Events.** For every mark that represents an event (marker text, sticky note, printed
   label, boxed text, drawn bar), report:
   - the anchor cell(s) it belongs to, and the resolved `start_date` / `end_date`
     (multi-day when a bar or arrow spans cells, e.g. a line from the 14th into the 15th);
   - the title as written, cleaned of obvious misspellings, and the raw characters;
   - any time written (`7:00PM`, `1:30`, `5:25AM-8:45AM`) exactly as written, with an
     `am_pm_written` flag. Code resolves times without AM/PM with the fixed rule in R4
     (1:00-6:59 PM, 7:00-11:59 AM), so this never depends on the model's guess;
   - `legibility`: `clear`, `uncertain` or `unreadable`, plus a 0-1 `confidence`;
   - `crossed_out` if the item is struck through, and `is_holiday_label` for pre-printed or
     decal holiday text;
   - **one item per marker colour**: text and a time in different colours in the same cell are
     separate items (R3). A time with no text of its own is an unreadable item with a time;
   - the medium (marker colour, sticky note colour) and a short location note.
4. **Unattached marks.** Decorations, doodles and marks that are not events (a drawing of a
   turkey, a bar with no text) are listed separately and are never turned into events unless
   they extend a nearby event.

### 4. Date-alignment check (code)
Claude's anchors are checked against the real calendar: for every anchor,
`resolved_date.weekday()` must equal the weekday of its column, and day numbers must increase
by one along each row. This catches the most damaging mistake (an event landing on the wrong
day) without any ground truth. One retry with the list of mismatches; if it still fails, the
affected items are tagged uncertain instead of being dropped.

### 5. Item rules and title rendering (code, not the model)

| Case | Rule | Calendar title |
|---|---|---|
| `legibility == unreadable` | Create the event on its date so it isn't lost | `[!] Unreadable Event` |
| `legibility == uncertain` or `confidence < WBCAL_UNCERTAIN_BELOW` (default 0.7) | Create normally | `[?] <title>` |
| Date came from a region that failed the alignment check | Create normally | `[?] <title>` |
| `crossed_out` | Treated as removed | (not created; deleted if it existed) |
| `is_holiday_label` and `WBCAL_INCLUDE_HOLIDAY_LABELS=false` (default) | Skipped | (not created) |
| Clear | Create normally | `<title>` |

Times then follow R4-R7: no AM/PM uses the fixed rule; start time only lasts
`WBCAL_DEFAULT_DURATION_MINUTES`; no time is all-day; a multi-day bar is one all-day event
with any same-colour times in its description.

The raw text, confidence, medium and location go into the event description, so you can see
in Google Calendar why something was tagged.

### 6. Repeatability
- Same image, same prompt version, same model: same cached reading (no second API call).
- Prompt, examples and schema are versioned files; every reading logs the prompt version,
  model, effort, token usage and cost.
- The eval harness runs the procedure over a fixed set of boards and reports how often two
  reads of the same board agree, so drift is measured, not guessed.
- Optional `WBCAL_CONSENSUS_READS=2` reads a changed board twice and only applies items both
  reads agree on (the rest become `[?]`). Off by default because it doubles cost.

## The contract (`src/wbcal/contract.py`, v1.0)

```python
class Legibility(StrEnum):
    CLEAR = "clear"
    UNCERTAIN = "uncertain"
    UNREADABLE = "unreadable"


class CellRef(BaseModel):  # rows and columns are 1-based from the top left
    row: int
    column: int


class GridLayout(BaseModel):
    description: str  # "Sunday-first monthly grid, Nov-Dec, rolling into Jan"
    columns: int
    rows: int
    column_weekdays: list[Weekday]  # weekday of each column, left to right
    month_labels: list[str]  # e.g. ["NOVEMBER rows 1-5", "DECEMBER rows 5-10"]


class DateAnchor(BaseModel):
    row: int
    column: int
    day_number: int
    date: dt.date  # resolved ISO date


class BoardEvent(BaseModel):
    title: str  # cleaned, as Claude best reads it ("" if unreadable)
    raw_text: str  # characters exactly as read
    start_date: dt.date
    end_date: dt.date  # == start_date for single-day events
    start_time_text: str | None = None  # as written, e.g. "1:30", "7:00PM"
    end_time_text: str | None = None
    am_pm_written: bool = False  # code applies R4 when False
    legibility: Legibility
    confidence: float  # 0-1, bounds enforced by Pydantic on our side
    crossed_out: bool = False
    is_holiday_label: bool = False
    color: str  # marker or sticky-note colour; one item per colour
    medium: str  # "green marker", "orange sticky note", "printed label"
    location_on_board: str  # "row 3, Wednesday cell, boxed in navy"
    anchors: list[tuple[int, int]]  # (row, column) of the cells it occupies


class WhiteboardReading(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    layout: GridLayout  # filled first
    anchors: list[DateAnchor]  # filled second
    events: list[BoardEvent]  # filled third
    non_event_marks: list[str]  # doodles, decorations, stray lines
```

Every field carries a `description` in the real file; those descriptions are part of the
prompt the model sees. Cells are a small `CellRef` model rather than tuples, because tuples
become `prefixItems` in JSON Schema, which structured outputs may not accept. The contract does
not reject an odd item (such as an end date before its start date): one bad item must not throw
away a whole reading, so `src/wbcal/rules.py` handles it and tags the event `[?]`.
