# 0012: Hand-picked board corners through a one-shot web page

- Status: proposed
- Date: 2026-12-13

## Context
Automatic board finding (the largest bright quadrilateral, [vision.md](../vision.md)) fails on
real installs: a white board on a white wall bleeds into the background, and other bright
things in the room can win. The existing fallback, `WBCAL_BOARD_CROP`, is an axis-aligned
rectangle typed in by hand, which can't follow a board seen at an angle and is hard to get right
without an image editor. Rule 6 of CLAUDE.md rules out markers or stickers on the board.

The Pi runs headless and is usually reached over SSH, so a desktop window (OpenCV `imshow`) is
not available, and the package ships `opencv-python-headless`, which has no GUI support.

## Decision
- `wbcal board select` lets the user click the board's four corners once. The corners are saved
  in `.env` as `WBCAL_BOARD_CORNERS` and, when set, replace automatic finding everywhere
  (`resolve_region` checks them first, ahead of `WBCAL_BOARD_CROP`). Blank by default, so
  nothing changes until the command is run; `wbcal board clear` blanks it again.
- The click UI is a single page served by the standard library's `http.server` from the
  machine running the command. The user opens the printed URL in any browser on the network,
  or through `ssh -L`. The URL carries a random token, the server stops after one save or
  cancel, and `--host 127.0.0.1` keeps it local. No new dependencies.
- Corners are stored as fractions of the frame, not pixels, so they survive a change of
  `WBCAL_CAMERA_SIZE` and can be picked on a photo of any resolution from the same camera.
  The rotation from `WBCAL_CAMERA_ROTATE` is applied before picking, as for every frame.
- `--corners` takes pixel coordinates for scripts and machines with no browser.

## Consequences
- Board finding can be fixed in a minute on a headless Pi, and perspective is corrected (the
  crop is warped, not just cut), which a rectangle could not do.
- Hand-picked corners don't follow the board if the camera or board moves; the user has to run
  `board select` again. `wbcal board show` writes a check image to make that easy to notice.
- The page listens on the network for the few minutes it is open. The token and the one-shot
  lifetime keep that small, and it only serves the one photo.
