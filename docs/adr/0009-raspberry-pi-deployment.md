# 0009: Running on a Raspberry Pi: system Python venv, systemd watchdog, heartbeat and metrics

- Status: accepted
- Date: 2026-12-09

## Context
Phase 6 makes the Pi the deployment target: the camera, an always-on service, a Docker
alternative, and numbers from a week of unattended running. Several questions came up.

1. picamera2 and its libcamera bindings are not on PyPI in a usable form; Raspberry Pi ships
   them as apt packages built for the system Python. The project manages dependencies with uv.
2. Raspberry Pi OS "bookworm" has Python 3.11; the project needs 3.12+.
3. A service that runs for weeks can hang without crashing (a camera driver that stops
   returning frames), and can start before the clock is set (the Pi has no clock battery), which
   would align the board to the wrong dates.
4. "Measure detector FPS, CPU, memory, Claude calls and cost per day" needs data collected on
   the Pi without extra services, and without wearing out the SD card.
5. The rollout starts with a day on the in-memory calendar. The pipeline's memory of what it
   wrote (S3, ADR 0004) was keyed by `WBCAL_CALENDAR_ID`, so a soak with that ID set would leave
   the live run believing the user had deleted every event it "wrote".
6. Camera Module 3 autofocus.

## Decision
- **System Python venv.** `scripts/install-pi.sh` installs `python3-picamera2` from apt and
  creates `.venv` with `/usr/bin/python3 --system-site-packages`, then `uv sync --locked
  --no-dev` with `UV_PYTHON_PREFERENCE=only-system`, so uv never swaps in a downloaded Python
  that can't see picamera2. picamera2 is not a project dependency; `PiCameraSource` imports it
  lazily and `wbcal doctor` checks it only when `WBCAL_FRAME_SOURCE=picamera`. Tests use a fake
  camera object.
- **Trixie or newer.** The install script refuses Python < 3.12 and says to flash the
  trixie-based image. No backport of the code to 3.11.
- **systemd `Type=notify` with a watchdog.** The loop sends `READY=1` when it starts watching
  and `WATCHDOG=1` with each heartbeat (a few lines of socket code, no `systemd` Python
  dependency). `WatchdogSec=30min`, because one reading can legitimately take minutes (strong
  tier, SDK retries) and no heartbeat is sent during it. `Restart=always`, `RestartSec=30`,
  `StartLimitIntervalSec=0`. The unit waits for `network-online.target` and `time-sync.target`,
  and the installer enables `systemd-time-wait-sync` so the latter really waits for NTP.
  Logs are JSON lines (`WBCAL_LOG_FORMAT=json`) in journald, made persistent and capped at
  200 MB. The unit runs as the installing user with basic hardening (read-only system and
  home except the repository folder).
- **Heartbeat file and metrics file.** `heartbeat.json` is rewritten every
  `WBCAL_HEARTBEAT_SECONDS` (60): time, FPS, CPU share, resident memory, health state.
  `wbcal health` fails when it is older than 15 minutes or the state is `down`; Docker uses it
  as the `HEALTHCHECK`. `metrics.jsonl` gets one line per reading and one performance sample
  per hour (about 25 short lines a day; kept, like `history.jsonl`). `wbcal report` joins it
  with the cost ledger into a per-day table for the README.
- **The in-memory calendar gets throwaway state.** With `WBCAL_CALENDAR_BACKEND=memory`, `wbcal
  run` uses an empty temporary checkpoint and the pipeline thread `board:memory`, whatever
  `WBCAL_CALENDAR_ID` says. Readings, the cost ledger, history and metrics are still recorded.
- **Focus once.** `WBCAL_CAMERA_AUTOFOCUS=once` (default) runs one autofocus cycle when the
  camera opens and then holds the lens; continuous autofocus would refocus when someone walks
  past, which the change detector sees as a whole-board change. `continuous` and `off` remain.
  Capture is 2304x1296 (the Camera Module 3's full-view binned mode) at 2 fps by default.
- **Docker image on Debian trixie's own Python.** The base is `debian:trixie-slim` with
  `python3` from apt, not a `python:` image, because Raspberry Pi's `python3-picamera2` is built
  for Debian's Python. On arm64 the image adds Raspberry Pi's apt archive (key fingerprint
  checked) and installs picamera2; on amd64 it doesn't. The image runs as a non-root user,
  `ENTRYPOINT ["wbcal"]`, `CMD ["run"]`. CI builds both architectures when the image's inputs
  change and imports picamera2 in the arm64 image; publishing to ghcr.io happens only for
  version tags or a manual run.

## Consequences
- Installing is one script on a fresh Pi, and the same `wbcal` commands work there as on a PC.
- The service survives crashes, hangs, camera unplugging, network loss and reboots without
  anyone logging in. A hang is noticed after 30 minutes at worst.
- The Docker image can't do everything the systemd install does: plain Docker doesn't restart
  an unhealthy container, and the camera needs a privileged container or a device list.
- Phantom and missed edits still need a person to compare `wbcal report --readings` with what
  they wrote; the app can't know when someone edited the board.
- To watch: CPU and memory on a Pi 4 at 2 fps; whether 30 minutes is the right watchdog;
  whether a one-shot focus holds through a day of temperature change.
