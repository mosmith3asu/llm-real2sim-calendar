"""``wbcal board``: pick the board's corners by hand when automatic finding gets it wrong.

``wbcal board select`` saves ``WBCAL_BOARD_CORNERS`` in ``.env``. From then on every board crop
uses those corners instead of automatic finding: the change detector's region in ``wbcal run``,
the warp before Claude reads, ``detect``, ``tune``, ``extract`` and ``filters``. Until it is run
(or after ``wbcal board clear``) nothing changes. See docs/vision.md.
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from wbcal.config import Settings, load_settings

if TYPE_CHECKING:
    from wbcal.vision.board import BoardRegion, Corners
    from wbcal.vision.frames import ImageArray

CORNERS_KEY = "WBCAL_BOARD_CORNERS"
ENV_TEMPLATE = Path(".env.example")
WARMUP_SECONDS = 2.0
"""Frames from the first seconds of a live camera are dropped while exposure and focus settle."""

board_app = typer.Typer(
    help="Pick the board's corners by hand (off until `wbcal board select` saves them).",
    no_args_is_help=True,
)


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=code)


def _grab_frame(settings: Settings, source: str | None) -> ImageArray:
    """One settled frame from ``source`` (or the configured camera), rotated as mounted."""
    from wbcal.sources import CameraOptions, open_source, source_from_settings
    from wbcal.vision.frames import FrameSourceError

    src = (
        open_source(source, camera=CameraOptions.from_settings(settings))
        if source
        else source_from_settings(settings)
    )
    last: ImageArray | None = None
    try:
        for frame in src.frames():
            last = frame.image
            if frame.timestamp >= WARMUP_SECONDS:
                break
    except FrameSourceError as exc:
        hint = (
            "\nIf the wbcal service is running it holds the camera: stop it with "
            "`sudo systemctl stop wbcal`, or pass a saved photo instead."
        )
        raise _fail(f"{exc}{hint}") from exc
    if last is None:
        raise _fail("the camera gave no frames")
    return last


def _load_image(photo: Path | None, settings: Settings, source: str | None) -> ImageArray:
    from wbcal.vision.frames import FrameSourceError, read_image

    if photo is None:
        typer.echo("Taking a photo with the camera...")
        return _grab_frame(settings, source)
    try:
        return read_image(photo)
    except FrameSourceError as exc:
        raise _fail(str(exc)) from exc


def _parse_pixel_corners(text: str, width: int, height: int) -> Corners:
    from wbcal.vision.corner_picker import parse_corners

    try:
        numbers = [float(p) for p in text.split(",")]
    except ValueError:
        numbers = []
    if len(numbers) != 8:
        msg = f"expected eight comma-separated pixel numbers x1,y1,...,x4,y4, got {text!r}"
        raise typer.BadParameter(msg)
    points = [[numbers[i] / width, numbers[i + 1] / height] for i in range(0, 8, 2)]
    try:
        return parse_corners({"corners": points}, width, height)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _lan_address() -> str:
    """This machine's address on the local network, for the URL to open from a laptop."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: nothing is sent for UDP connect
            return str(probe.getsockname()[0])
    except OSError:
        return socket.gethostname()


def _write_preview(image: ImageArray, region: BoardRegion, out: Path) -> None:
    """The photo with the outline, beside the rectified crop Claude would get."""
    import cv2
    import numpy as np

    from wbcal.vision.board import draw_region, warp_board

    outlined = draw_region(image, region)
    warped = warp_board(image, region, 1200)
    height = 720
    panels = [
        cv2.resize(p, (max(1, round(p.shape[1] * height / p.shape[0])), height))
        for p in (outlined, warped)
    ]
    panels = [p if p.ndim == 3 else cv2.cvtColor(p, cv2.COLOR_GRAY2BGR) for p in panels]
    gap = np.full((height, 16, 3), 255, dtype=np.uint8)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), np.hstack([panels[0], gap, panels[1]]))


def _pick_in_browser(image: ImageArray, initial: Corners | None, host: str, port: int) -> Corners:
    from wbcal.vision.corner_picker import CornerPicker

    try:
        picker = CornerPicker(image, host=host, port=port, initial=initial)
    except OSError as exc:
        raise _fail(f"cannot listen on {host}:{port} ({exc}); try --port") from exc
    where = _lan_address() if host in ("0.0.0.0", "") else host  # noqa: S104
    typer.echo(
        "\nOpen this page in a browser and click the four corners of the calendar:\n"
        f"  http://{where}:{picker.port}{picker.path}\n"
        "Over SSH without a shared network, forward the port first:\n"
        f"  ssh -L {picker.port}:localhost:{picker.port} <user>@<pi>  then open\n"
        f"  http://localhost:{picker.port}{picker.path}\n"
        "Waiting for Save (Ctrl-C to stop)..."
    )
    try:
        result = picker.serve()
    except KeyboardInterrupt:
        picker.close()
        typer.echo("\nStopped; nothing was changed.")
        raise typer.Exit(code=130) from None
    if result.corners is None:
        typer.echo("Cancelled; nothing was changed.")
        raise typer.Exit(code=1)
    return result.corners


@board_app.command()
def select(
    photo: Annotated[
        Path | None,
        typer.Argument(help="A photo from the camera as mounted. Blank: take one now."),
    ] = None,
    source: Annotated[
        str | None,
        typer.Option("--source", help="Take the photo from this source, e.g. webcam:/dev/..."),
    ] = None,
    corners: Annotated[
        str | None,
        typer.Option(
            "--corners",
            help="Skip the page: corners in photo pixels, x,y for top-left, top-right, "
            "bottom-right, bottom-left.",
        ),
    ] = None,
    host: Annotated[
        str, typer.Option("--host", help="Address to serve the page on (127.0.0.1: this machine).")
    ] = "0.0.0.0",  # noqa: S104 - the page is opened from another computer
    port: Annotated[int, typer.Option("--port", min=0, max=65535)] = 8765,
    preview: Annotated[
        Path | None,
        typer.Option("--preview", help="Where to write the check image. Default: state dir."),
    ] = None,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Click the board's four corners on a photo and save them for every later read."""
    from wbcal.envfile import set_values
    from wbcal.vision.board import BoardRegion, find_board, format_corners

    settings = load_settings(env_file)
    image = _load_image(photo, settings, source)
    height, width = image.shape[:2]
    if settings.camera_rotate and photo is None:
        typer.echo(f"Photo is {width}x{height} after WBCAL_CAMERA_ROTATE={settings.camera_rotate}.")
    snapshot = settings.state_dir / "board_select.jpg"
    if photo is None:
        import cv2

        snapshot.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(snapshot), image)
        typer.echo(f"Saved the photo to {snapshot}")
    if corners is not None:
        picked = _parse_pixel_corners(corners, width, height)
    else:
        initial = settings.board_corners
        if initial is None:
            found = find_board(image)
            initial = found.to_fractions(width, height) if found else None
        picked = _pick_in_browser(image, initial, host, port)
    text = format_corners(picked)
    set_values(env_file, {CORNERS_KEY: text}, template=ENV_TEMPLATE)
    typer.echo(f"Saved {CORNERS_KEY}={text} in {env_file}.")
    out = preview or settings.state_dir / "board_preview.jpg"
    _write_preview(image, BoardRegion.from_fractions(picked, width, height), out)
    typer.echo(
        f"Check image (outline | what Claude reads) written to {out}\n"
        "Every board read now uses these corners. If the service is running, restart it:\n"
        "  sudo systemctl restart wbcal\n"
        "Undo with `wbcal board clear`."
    )


@board_app.command()
def show(
    photo: Annotated[
        Path | None,
        typer.Argument(help="A photo to outline. Blank: take one with the camera."),
    ] = None,
    source: Annotated[str | None, typer.Option("--source")] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Check image. Default: state dir.")
    ] = None,
    env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env"),
) -> None:
    """Show which board region reads use now, and write a check image."""
    from wbcal.vision.board import RegionSource, check_manual_corners, resolve_region

    settings = load_settings(env_file)
    if settings.board_corners is not None:
        problem = check_manual_corners(settings.board_corners)
        if problem is not None:
            raise _fail(f"{CORNERS_KEY} is not usable: {problem}; run `wbcal board select`")
    image = _load_image(photo, settings, source)
    region = resolve_region(image, settings.board_crop, settings.board_corners)
    if settings.board_corners is not None:
        typer.echo(f"Hand-picked corners ({CORNERS_KEY}) are on.")
    elif settings.board_crop is not None:
        typer.echo("The fixed crop (WBCAL_BOARD_CROP) is on.")
    elif region.source is RegionSource.DETECTED:
        typer.echo("Automatic board finding (no hand-picked corners saved).")
    else:
        typer.echo(
            "Automatic board finding found no board, so the whole frame is read. "
            "Pick the corners with `wbcal board select`."
        )
    path = out or settings.state_dir / "board_preview.jpg"
    _write_preview(image, region, path)
    typer.echo(f"Check image written to {path}")


@board_app.command()
def clear(env_file: Annotated[Path, typer.Option("--env-file")] = Path(".env")) -> None:
    """Forget the hand-picked corners and go back to automatic board finding."""
    from wbcal.envfile import read_value, set_values

    if read_value(env_file, CORNERS_KEY) is None:
        typer.echo(f"No {CORNERS_KEY} in {env_file}; automatic board finding is already on.")
        return
    set_values(env_file, {CORNERS_KEY: ""})
    typer.echo(
        f"Cleared {CORNERS_KEY} in {env_file}; automatic board finding is back on.\n"
        "If the service is running, restart it: sudo systemctl restart wbcal"
    )


def register(app: typer.Typer) -> None:
    app.add_typer(board_app, name="board")
