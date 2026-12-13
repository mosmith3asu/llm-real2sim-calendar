"""A one-shot web page for clicking the board's four corners (``wbcal board select``).

The Pi usually runs headless and is reached over SSH, so an OpenCV window is not an option.
Instead this serves the photo and a small click UI on a local port; the user opens the printed
URL in a browser on any computer on the same network (or through ``ssh -L``). The page posts
the four corners back as fractions of the photo, the server checks them and stops.

Only the standard library is used. The URL carries a random token, so other machines on the
network can't post corners or fetch the photo by guessing the port.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import resources
from typing import Any

import cv2
import numpy as np

from wbcal.vision.board import Corners, check_manual_corners, order_corners
from wbcal.vision.frames import ImageArray

PREVIEW_LONG_EDGE = 1600
"""The photo is shrunk to this for the page; corners are fractions, so precision is kept."""

MAX_BODY_BYTES = 4096


@dataclass(frozen=True, slots=True)
class PickResult:
    """What the user did on the page: saved four corners, or cancelled."""

    corners: Corners | None

    @property
    def cancelled(self) -> bool:
        return self.corners is None


def parse_corners(payload: Any, width: int, height: int) -> Corners:
    """Corners from the page's JSON (``{"corners": [[x, y], ...]}``, fractions), in order.

    The clicks can come in any order; they are sorted in pixels of the ``width x height``
    photo (as the page does), so a tall or wide photo gets the same labels on both sides.

    Raises ``ValueError`` with a message for the user when they can't be a board.
    """
    raw = payload.get("corners") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or len(raw) != 4:
        msg = "click exactly four corners"
        raise ValueError(msg)
    try:
        points = np.array([[float(x), float(y)] for x, y in raw], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        msg = "corners must be pairs of numbers"
        raise ValueError(msg) from exc
    points = np.clip(points, 0.0, 1.0) * (width, height)
    tl, tr, br, bl = ((x / width, y / height) for x, y in order_corners(points))
    corners = (tl, tr, br, bl)
    problem = check_manual_corners(corners)
    if problem is not None:
        raise ValueError(problem)
    return corners


def _page_html() -> str:
    return resources.files("wbcal.vision").joinpath("corner_picker.html").read_text("utf-8")


def _jpeg(image: ImageArray) -> bytes:
    height, width = image.shape[:2]
    scale = min(1.0, PREVIEW_LONG_EDGE / max(height, width))
    if scale < 1.0:
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        image = np.asarray(cv2.resize(image, size, interpolation=cv2.INTER_AREA), dtype=np.uint8)
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:  # pragma: no cover - encoding an 8-bit image does not fail
        msg = "could not encode the photo as JPEG"
        raise RuntimeError(msg)
    return bytes(data.tobytes())


class CornerPicker:
    """Serve ``image`` with the click UI until the user saves or cancels."""

    def __init__(
        self,
        image: ImageArray,
        *,
        host: str = "0.0.0.0",  # noqa: S104 - the user opens it from another computer
        port: int = 8765,
        initial: Corners | None = None,
        token: str | None = None,
    ) -> None:
        self.token = token or secrets.token_urlsafe(8)
        self._photo = _jpeg(image)
        height, width = image.shape[:2]
        self._size = (width, height)
        self._config = json.dumps(
            {
                "width": width,
                "height": height,
                "initial": [list(p) for p in initial] if initial else None,
            }
        )
        self._result: PickResult | None = None
        self._server = HTTPServer((host, port), self._handler())
        self._server.timeout = 0.5

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def path(self) -> str:
        return f"/{self.token}/"

    def close(self) -> None:
        self._server.server_close()

    def serve(self, *, keep_going: Callable[[], bool] = lambda: True) -> PickResult:
        """Handle requests until the page saves or cancels (or ``keep_going`` turns false)."""
        try:
            while self._result is None and keep_going():
                self._server.handle_request()
        finally:
            self.close()
        return self._result or PickResult(corners=None)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        picker = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "wbcal-board-select"

            def log_message(self, format: str, *args: Any) -> None:
                """Keep the terminal quiet; the CLI prints what matters."""

            def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                self._send(status, json.dumps(payload).encode(), "application/json")

            def do_GET(self) -> None:
                if self.path == picker.path:
                    html = _page_html().replace("__CONFIG__", picker._config)
                    self._send(HTTPStatus.OK, html.encode(), "text/html; charset=utf-8")
                elif self.path == picker.path + "photo.jpg":
                    self._send(HTTPStatus.OK, picker._photo, "image/jpeg")
                else:
                    self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY_BYTES:
                    self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
                    return
                body = self.rfile.read(length)
                if self.path == picker.path + "cancel":
                    picker._result = PickResult(corners=None)
                    self._json(HTTPStatus.OK, {"ok": True})
                    return
                if self.path != picker.path + "corners":
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return
                try:
                    corners = parse_corners(json.loads(body or b"null"), *picker._size)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                picker._result = PickResult(corners=corners)
                self._json(HTTPStatus.OK, {"ok": True})

        return Handler
