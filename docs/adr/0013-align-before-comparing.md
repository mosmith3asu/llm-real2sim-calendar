# 0013: Line up the camera frames before comparing them

- Status: accepted
- Date: 2026-12-22

## Context
ADR 0005 asked for the detector's numbers to be re-checked on real Pi recordings. On the 01-add
take from 2026-12-21 (one sticky note), the detector reported 15.3% of the board changed, and the
change mask covered every vertical grid line. The picture had moved by about 1.4 px at the
640 px working width after the person stepped away, probably because the webcam refocused.

Lowering the sensitivity would hide real edits: the note itself is 0.6% of the board. The false
area also means a refocus with no edit at all could trigger a paid Claude read (spec C1).

## Decision
- When a frame is still, not occluded and looks changed, estimate the small camera movement since
  the last-read frame with OpenCV's `findTransformECC` (a homography, searched at half size), warp
  the last-read frame by it, and measure the change again. The smaller of the two areas counts.
- Only accept movements of at most 1% of the board width at the corners. Anything larger is a
  moved camera or a failed fit, and the frames are compared as they are.
- The sensitivity presets don't change.

## Consequences
- 01-add drops from 15.3% to 0.6% changed. `wbcal tune` gives the same reads at every preset on
  the six scenarios and five real takes as before.
- One alignment takes about 50 ms on a cloud x86 machine. It runs only on still frames that look
  changed, not on every frame. The time on a Pi has not been measured.
- A slow drift larger than 1% still shows as a change, which leads to one extra read.
