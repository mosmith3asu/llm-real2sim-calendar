# Changelog

Notable changes, newest first. Versions follow [Semantic Versioning](https://semver.org/).

## 1.0.0 (2026-12-22)

First release.

- **Reading.** Claude reads a photo of any hand-drawn calendar into the `WhiteboardReading`
  contract with structured outputs. Haiku reads first; a shaky reading escalates to a second read
  (`model` by default, `effort` and `region` opt-in). Uncertain items become `[?] <title>` and
  unreadable ones `[!] Unreadable Event`.
- **Change detection.** OpenCV compares each frame with the last board read, lines the frames up
  first, and sends one read per edit once the board is still. Three sensitivity presets and
  `wbcal tune`.
- **Board and image.** Automatic board finding, corners picked by hand with `wbcal board select`,
  and optional image filters with `wbcal filters tune`.
- **Sync.** A deterministic diff engine, guards for mass deletes and empty readings, and a
  calendar MCP server that only touches events wbcal created. Google Calendar backend with
  least-privilege access.
- **Running it.** Guided setup (`wbcal init`, `wbcal doctor`), a live loop with a monthly budget,
  Raspberry Pi install script with a systemd service, and a multi-arch Docker image.
- **Evals.** 50 synthetic and 2 real labelled boards, free replay of recorded responses in CI, a
  model by effort grid, and escalation comparisons.
- **Demo.** `wbcal demo` collects the material behind the
  [demo video](https://youtu.be/8EWYM9dkxX8).
