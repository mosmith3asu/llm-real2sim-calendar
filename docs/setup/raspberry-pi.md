# Raspberry Pi setup (Phase 6)

> Do this last. Everything else runs on a laptop with a webcam, a video file, or synthetic
> frames. By the time you get here the Pi is only a deployment target: set up and test Claude
> and Google on your PC first ([Claude API](anthropic.md), [Google Calendar](google-calendar.md)).

The app runs as a systemd service, `wbcal.service`, that restarts itself after crashes, camera
hiccups and reboots. A Docker image is the alternative (see [Docker](#docker) below). Why it is
built this way is in [ADR 0009](../adr/0009-raspberry-pi-deployment.md).

## 1. Hardware

- Raspberry Pi 4 or 5 (2 GB RAM is plenty), a good power supply and a 16 GB+ SD card.
- A camera, either of these:
  - **A USB webcam** (`WBCAL_FRAME_SOURCE=webcam`). Any UVC webcam that does 1080p works; the
    app asks for 1920x1080 in MJPG, which keeps 1080p at full speed over USB (uncompressed,
    many webcams manage only 5 fps at that size, or refuse it). A 720p-only webcam works, but
    small handwriting across a big board reads less reliably. Autofocus webcams are focused
    once at start-up and then held, like the Camera Module 3. Plug it into a USB port directly,
    not through an unpowered hub.
  - **An official camera module** (`WBCAL_FRAME_SOURCE=picamera`). **Camera Module 3** is
    recommended: its autofocus is run once at start-up and then held still, so the board stays
    sharp without the lens hunting when someone walks past (`WBCAL_CAMERA_AUTOFOCUS`).
    Fixed-focus modules (v2, HQ) work too.
- A mount that sees the whole board, square on if you can. Nothing is attached to the board.

## 2. Operating system

Flash **Raspberry Pi OS (64-bit)** based on **Debian 13 "trixie"** or newer with Raspberry Pi
Imager. In the imager's settings, set a hostname, your user, Wi-Fi, your **time zone**, and
turn on SSH. The app needs Python 3.12+, which trixie ships (3.13); the older "bookworm" image
has 3.11 and won't work.

Then check the camera:

```bash
# USB webcam (v4l2-ctl is in v4l-utils, which install-pi.sh installs)
sudo apt install -y v4l-utils
v4l2-ctl --list-devices                         # your webcam and its /dev/video* devices
v4l2-ctl -d /dev/video0 --list-formats-ext      # should list MJPG with 1920x1080

# Pi camera module
rpicam-hello --list-cameras                     # should list your camera module
```

A USB webcam usually shows two devices, such as `/dev/video0` and `/dev/video1`; the first is
the one with pictures. The numbers can change when other USB devices are plugged in, so for a
setup that survives reboots use the webcam's stable path from `ls /dev/v4l/by-id/` (the one
ending in `-video-index0`) as `WBCAL_FRAME_SOURCE_ARG`.

## 3. Install

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/mosmith3asu/llm-real2sim-calendar && cd llm-real2sim-calendar
./scripts/install-pi.sh
```

`install-pi.sh` (run it as your user, not with `sudo`; it asks for `sudo` itself):

1. installs `python3-picamera2` (for a camera module; it can't come from PyPI), `v4l-utils`
   (to list USB webcams) and `uv`,
2. creates `.venv` with the system Python and `--system-site-packages`, so the app sees
   picamera2, and installs the locked dependencies into it,
3. installs and enables `wbcal.service`, makes the service wait for the network and for the
   clock to be set by NTP (the Pi has no clock battery), and keeps logs across reboots
   (capped at 200 MB),
4. shows which camera `.env` picks and, for a webcam, the `/dev/video*` devices it sees,
5. starts the service if a `.env` is present.

Run `./scripts/install-pi.sh --dry-run` to see every step without changing anything. Rerun the
script after `git pull` to update. `--uninstall` removes the service and keeps your data.

## 4. Bring your settings over from your PC

The easiest path is to copy what `wbcal init` made on your PC: `.env` and `secrets/`
(`credentials.json` and `token.json`). From the PC (PowerShell or cmd on Windows 10+ have `scp`):

```bash
scp .env pi@<pi-host>:~/wbcal-setup/
scp -r secrets pi@<pi-host>:~/wbcal-setup/
```

Then on the Pi:

```bash
./scripts/install-pi.sh --from ~/wbcal-setup --no-start
nano .env
```

Change these lines in the Pi's `.env`:

```ini
ANTHROPIC_API_KEY=sk-ant-...        # the service can't see environment variables from your PC
WBCAL_CALENDAR_BACKEND=memory       # for the first day (step 6); "google" after that

# USB webcam
WBCAL_FRAME_SOURCE=webcam
WBCAL_FRAME_SOURCE_ARG=0            # or /dev/v4l/by-id/usb-...-video-index0
WBCAL_CAMERA_SIZE=                  # blank: 1920x1080 for a webcam
WBCAL_CAMERA_FOURCC=MJPG

# or a Pi camera module
WBCAL_FRAME_SOURCE=picamera
WBCAL_FRAME_SOURCE_ARG=0
WBCAL_CAMERA_SIZE=                  # blank: 2304x1296 for the Pi camera
```

Keep one of the two camera blocks. If your `.env` came from an older `.env.example`, it may
say `WBCAL_CAMERA_SIZE=2304x1296`, which is the Camera Module 3's size: clear it for a webcam.

`.env` is readable only by you (`install-pi.sh` sets mode 600). Run `.venv/bin/wbcal doctor`
to check everything; with `WBCAL_CALENDAR_BACKEND=google`, add `--online` to test Google too.

### Google sign-in that lasts

If your Google OAuth app is **External** and still in **Testing**, Google expires the sign-in
after 7 days and the sync stops (you'd see `invalid_grant` in the logs and in `wbcal status`).
For an always-on Pi, open **Google Auth platform > Audience** and click **Publish app**, then
sign in again once (`wbcal auth google --force` on the PC, and copy `secrets/token.json` over
again). Details are in [Google Calendar setup](google-calendar.md#2-configure-the-consent-screen-google-auth-platform).
If Google won't let you publish, the sign-in has to be renewed weekly: sign in on the PC and
copy the token, or sign in on the Pi through an SSH port forward
([headless sign-in](google-calendar.md#signing-in-on-a-headless-raspberry-pi)).

## 5. Point the camera

```bash
.venv/bin/wbcal capture board.jpg                       # one photo from the camera
.venv/bin/wbcal calibrate board.jpg --out preview.jpg   # where the board is
```

Copy `board.jpg` and `preview.jpg` to your PC to look at them. With a webcam, `capture` logs
`camera_opened` with the size the webcam really gives; if it is less than you asked for, it
also logs `camera_size_adjusted` (see [Troubleshooting](#troubleshooting)). If the outline in
`preview.jpg` is wrong or missing, click the board's four corners yourself:

```bash
.venv/bin/wbcal board select board.jpg   # prints a URL; open it in your laptop's browser
```

It works over SSH with no display on the Pi: the page is served from the Pi, and the corners
are saved as `WBCAL_BOARD_CORNERS` in `.env` and used for every read from then on (details and
the `ssh -L` route in [vision.md](../vision.md#picking-the-corners-by-hand)). To pick a sensitivity, record a few minutes in which you make two or
three small edits, noting the second you finish each one, then compare the presets (free, no
Claude calls):

```bash
.venv/bin/wbcal capture clip --seconds 300
.venv/bin/wbcal tune --source clip --interval 0.5 --edits 60,150,240
```

Optionally, let Haiku pick image filters for this camera and light (it asks how many Claude
queries it may spend, after showing the cost of one; see [image filters](../image-filters.md)):

```bash
.venv/bin/wbcal capture photos/board1.jpg               # 3-5 photos, at different times of day
.venv/bin/wbcal filters tune photos/
```

## 6. Roll out in two steps

1. **A day on the fake calendar.** With `WBCAL_CALENDAR_BACKEND=memory`, start the service
   (`sudo systemctl restart wbcal`) and use the board normally for a day. Claude is called (it
   costs about a cent a reading), but nothing is written to Google. The fake calendar's state is
   thrown away when the service stops, so it can't affect the live run. Then check:

   ```bash
   .venv/bin/wbcal report --days 1 --readings
   ```

   Every edit you made should match one reading with the right changes. A reading with no edit
   behind it is a phantom (raise `WBCAL_SENSITIVITY` toward `low`); an edit with no reading is
   a miss (toward `high`). The photos Claude read are in `data/runtime/images/`.
2. **Live.** Set `WBCAL_CALENDAR_BACKEND=google` and `sudo systemctl restart wbcal`. The first
   reading syncs the whole board to your calendar.

## 7. Operate

```bash
sudo systemctl status wbcal          # running? restarts?
journalctl -u wbcal -f               # live logs (JSON lines)
.venv/bin/wbcal status               # health, last reading, spend this month
.venv/bin/wbcal health               # exit 0 if the loop is alive (used by Docker)
.venv/bin/wbcal report --days 7      # per-day numbers, see below
```

If something persists (three failed readings, the camera gone, the budget reached), a
`[!] Whiteboard sync is down` all-day event appears in your calendar with the reason, and
disappears once a reading works again. If the loop itself hangs (say, the camera driver stops
returning frames), systemd's watchdog restarts the service after 30 minutes without a
heartbeat (`--watchdog` on `install-pi.sh` changes it).

## 8. Measure

The loop writes a heartbeat every `WBCAL_HEARTBEAT_SECONDS` (60) to
`data/runtime/heartbeat.json`, and to `data/runtime/metrics.jsonl` one line per reading plus a
performance sample every hour. `wbcal report` turns them into one row per day, with the Claude
calls and cost from the cost ledger:

| Day | Hours watched | FPS | CPU % | Peak MB | Detections | Readings | Changes (+/~/-) | Claude calls | Cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|

CPU % is the share of one core. Paste the table for the week-long run into the README
(Phase 6 is done after a week of unattended running with no missed or phantom edits).

## Docker

A multi-arch image (amd64 and arm64) runs the same thing in a container. On a Pi it includes
picamera2 from Raspberry Pi's apt archive, and a USB webcam works through OpenCV. From the
repository folder, with `.env` and `secrets/` in place:

```bash
docker compose up -d --build      # or pull the published image once a release is tagged
docker compose logs -f
docker compose exec wbcal wbcal status
docker compose exec wbcal wbcal report --days 7
```

`compose.yaml` takes the camera from `WBCAL_FRAME_SOURCE` in `.env` (the Pi camera if it is not
set) and runs the container `privileged` with `/run/udev` mounted, which is the simple,
reliable way to give the camera every device it needs. For a narrower setup, replace
`privileged: true` with `devices:` entries: for a USB webcam only its device
(`- /dev/video0:/dev/video0`); for a camera module `/dev/media*`, `/dev/video*` and
`/dev/dma_heap` (the exact names depend on the Pi model; `ls /dev/media* /dev/video* /dev/dma_heap`).
Devices are passed when the container starts, so restart it after replugging a webcam. In the
container, give the webcam as a number (`WBCAL_FRAME_SOURCE_ARG=0`): the `/dev/v4l/by-id/` paths
exist only on the Pi itself. Docker
restarts the container if it exits, and marks it unhealthy when `wbcal health` fails (no
heartbeat for 15 minutes, or the sync is down), but plain Docker doesn't restart an unhealthy
container; the systemd install does.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `picamera2 is not available` | `sudo apt install python3-picamera2`, then rerun `install-pi.sh` (it rebuilds the venv with `--system-site-packages`). |
| `cannot open webcam 0` | The webcam isn't at `/dev/video0`. `v4l2-ctl --list-devices` and `wbcal doctor` show where it is; set `WBCAL_FRAME_SOURCE_ARG` to that number or to its `/dev/v4l/by-id/...-video-index0` path. Unplug and replug it, and check `dmesg` for USB errors. |
| `camera_size_adjusted` in the logs (webcam) | The webcam doesn't do the requested size and gave the nearest one. `v4l2-ctl -d /dev/video0 --list-formats-ext` lists its sizes under MJPG; set `WBCAL_CAMERA_SIZE` to the largest one. Under 1280x720, small writing will be hard to read. |
| `camera_fourcc_unsupported` (webcam) | The webcam has no MJPG. Set `WBCAL_CAMERA_FOURCC=auto`; at 1080p it may then be slow, which is fine at 2 frames a second as long as frames arrive. |
| Photos sideways or upside down | Set `WBCAL_CAMERA_ROTATE` to the degrees that turn the picture upright, clockwise: `90` if the board appears turned to the left, `270` if turned to the right, `180` if upside down. Check with `wbcal capture board.jpg`. |
| Webcam photos blurry | The webcam's autofocus didn't settle in the 2 s at start-up. Try `WBCAL_CAMERA_AUTOFOCUS=continuous`, or `off` with a fixed-focus webcam. |
| `cannot open Pi camera 0` / "Device or resource busy" | Another program has the camera (stop `rpicam-*` apps). Check the ribbon cable and `rpicam-hello --list-cameras`. |
| `Python 3.11 is too old` from `install-pi.sh` | Reflash with the trixie-based Raspberry Pi OS. |
| Dates one day off after a reboot | The clock wasn't set yet. `timedatectl` should say "System clock synchronized: yes"; the service waits for it. |
| `invalid_grant` after a week | Testing-mode sign-in expiry; see [Google sign-in that lasts](#google-sign-in-that-lasts). |
| Service restarts every 30 minutes | The loop isn't sending heartbeats: check `journalctl -u wbcal` for camera errors. |
