# ruff: noqa: RUF001  (typographic minus and times signs in chart labels)
"""Draw the figures in README.md and save them to docs/images/.

Run from the repository root (matplotlib is not a project dependency, so ``--with`` adds it):

    uv run --with matplotlib python scripts/readme_figures.py \
        --demo demo_materials/20261218-1428 --calendar calendar_screenshot.png

``--demo`` is a folder made by ``wbcal demo`` (with its ``takes/`` frames), and
``--calendar`` a screenshot of the synced Google Calendar month view. The charts only need the
numbers below, so ``--only charts`` redraws them without either. Every number comes from an eval
report in docs/evals/ or docs/escalation.md; the source is named next to it.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.colors import LinearSegmentedColormap, LogNorm
from PIL import Image, ImageDraw, ImageFont

from wbcal.vision.filters import ImageFilters, apply_filters

OUT = Path("docs/images")
TEST_CASE = Path("test_cases/test_case_1/test_case_1.jpg")

# ------------------------------------------------------------------ style

INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
RED = "#dc3c3d"
GREEN = "#0aac23"
SEQ = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
FONT_DIR = Path("/usr/share/fonts/opentype/inter")


def _font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = FONT_DIR / f"Inter-{weight}.otf"
    if path.exists():
        return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size)


def _mono(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def _style() -> None:
    for f in FONT_DIR.glob("Inter-*.otf"):
        font_manager.fontManager.addfont(str(f))
    mpl.rcParams.update(
        {
            "font.family": "Inter" if FONT_DIR.exists() else "DejaVu Sans",
            "font.size": 11,
            "text.color": INK,
            "axes.labelcolor": INK_2,
            "axes.edgecolor": GRID,
            "xtick.color": INK_2,
            "ytick.color": INK_2,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "figure.dpi": 100,
            "savefig.dpi": 200,
            "savefig.bbox": "tight",
            "savefig.facecolor": "white",
        }
    )


# ------------------------------------------------------------------ data

MODELS = ["Haiku 5.5", "Sonnet 5.5", "Opus 5.5"]
EFFORTS = ["low", "medium", "high"]
MODEL_COLORS = [BLUE, ORANGE, AQUA]
EFFORT_MARKERS = ["o", "s", "^"]


@dataclass(frozen=True)
class Cell:
    correct: int  # matched events, summed over the 3 reads
    precision: float
    f1: float
    cost: float  # USD per board, one read


# docs/evals/2026-12-19-grid-no-escalation-test_case_1.md (eval-grid run 50444302950):
# test_case_1, 29 scored events, 3 independent reads per cell, no escalation.
GRID_RUN = {
    ("Haiku 5.5", "low"): Cell(75, 0.926, 0.893, 0.0079),
    ("Haiku 5.5", "medium"): Cell(80, 0.941, 0.930, 0.0084),
    ("Haiku 5.5", "high"): Cell(80, 0.964, 0.941, 0.0114),
    ("Sonnet 5.5", "low"): Cell(80, 0.964, 0.941, 0.0938),
    ("Sonnet 5.5", "medium"): Cell(84, 0.966, 0.966, 0.0995),
    ("Sonnet 5.5", "high"): Cell(84, 0.966, 0.966, 0.1121),
    ("Opus 5.5", "low"): Cell(84, 0.966, 0.966, 0.1708),
    ("Opus 5.5", "medium"): Cell(85, 0.966, 0.971, 0.2028),
    ("Opus 5.5", "high"): Cell(84, 0.966, 0.966, 0.2110),
}
LABELLED = 87  # 29 events x 3 reads


def score(c: Cell) -> float:
    """Net score (TP - FP - FN) / N over all reads of a cell."""
    predicted = round(c.correct / c.precision)
    fp = predicted - c.correct
    fn = LABELLED - c.correct
    return (c.correct - fp - fn) / LABELLED


def _matrix(fn: object) -> np.ndarray:
    return np.array([[fn(GRID_RUN[(m, e)]) for e in EFFORTS] for m in MODELS])  # type: ignore[operator]


# ------------------------------------------------------------------ charts


def heatmaps() -> None:
    scores = _matrix(score)
    f1 = _matrix(lambda c: c.f1)
    cost = _matrix(lambda c: c.cost)
    cmap = LinearSegmentedColormap.from_list("seq", SEQ)

    # Score heatmap
    fig, ax = plt.subplots(figsize=(6.6, 4.6))
    ax.imshow(scores, cmap=cmap, vmin=0.6, vmax=0.95)
    for i in range(3):
        for j in range(3):
            dark = scores[i, j] > 0.82
            col = "white" if dark else INK
            ax.text(
                j,
                i - 0.08,
                f"{scores[i, j]:.3f}",
                ha="center",
                va="center",
                fontsize=15,
                fontweight="bold",
                color=col,
            )
            ax.text(
                j,
                i + 0.22,
                f"F1 {f1[i, j]:.3f}  ·  ${cost[i, j]:.3f}",
                ha="center",
                va="center",
                fontsize=8,
                color=col,
            )
    _grid_axes(ax)
    ax.set_title("Score = (TP − FP − FN) / N", loc="left", fontsize=12, fontweight="bold")
    fig.text(
        0.0,
        -0.02,
        "test_case_1: 29 events, 3 reads per cell, no escalation. Cost is per board read.",
        fontsize=8,
        color=INK_2,
    )
    fig.savefig(OUT / "grid_score_heatmap.png")
    plt.close(fig)

    # Gain per extra cost, relative to Haiku low
    base_s, base_c = scores[0, 0], cost[0, 0]
    with np.errstate(invalid="ignore"):
        gain = (scores - base_s) / ((cost - base_c) * 100)  # score per extra cent
    gain[0, 0] = np.nan
    fig, ax = plt.subplots(figsize=(6.6, 4.6))
    norm = LogNorm(vmin=0.01, vmax=3)
    shown = np.where(np.isnan(gain), 0.01, gain)
    ax.imshow(shown, cmap=cmap, norm=norm)
    for i in range(3):
        for j in range(3):
            if i == 0 and j == 0:
                ax.add_patch(plt.Rectangle((-0.5, -0.5), 1, 1, color="#efefef"))
                ax.text(
                    0,
                    0,
                    f"baseline\n{base_s:.3f} · ${base_c:.4f}",
                    ha="center",
                    va="center",
                    fontsize=9,
                    color=INK_2,
                )
                continue
            dark = gain[i, j] > 0.2
            col = "white" if dark else INK
            ax.text(
                j,
                i - 0.08,
                f"{gain[i, j]:.3g}",
                ha="center",
                va="center",
                fontsize=15,
                fontweight="bold",
                color=col,
            )
            ax.text(
                j,
                i + 0.22,
                f"+{scores[i, j] - base_s:.3f} for +{(cost[i, j] - base_c) * 100:.2f}¢",
                ha="center",
                va="center",
                fontsize=8,
                color=col,
            )
    _grid_axes(ax)
    ax.set_title(
        "Score gained per extra cent, vs Haiku low", loc="left", fontsize=12, fontweight="bold"
    )
    fig.text(
        0.0,
        -0.02,
        "(Score − Score₀) / (cost − cost₀), cost in cents per board. Log colour scale.",
        fontsize=8,
        color=INK_2,
    )
    fig.savefig(OUT / "grid_gain_per_cost_heatmap.png")
    plt.close(fig)

    # Cost vs score with the Pareto frontier
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    pts = [(cost[i, j], scores[i, j], i, j) for i in range(3) for j in range(3)]
    front, best = [], -1.0
    for c, s, _i, _j in sorted(pts):
        if s > best:
            front.append((c, s))
            best = s
    ax.plot(*zip(*front, strict=True), color=GRID, lw=2, zorder=1)
    for c, s, i, j in pts:
        ax.scatter(
            c,
            s,
            s=80,
            color=MODEL_COLORS[i],
            marker=EFFORT_MARKERS[j],
            edgecolor="white",
            linewidth=1.5,
            zorder=3,
        )
    for i, m in enumerate(MODELS):
        c, s = cost[i, 2], scores[i, 2]
        ax.annotate(
            m,
            (cost[i, 0], scores[i, 0]),
            xytext=(0, -16),
            textcoords="offset points",
            ha="center",
            fontsize=9,
            color=INK,
        )
        del c, s
    ax.annotate(
        "Pareto frontier",
        front[-1],
        xytext=(-60, 10),
        textcoords="offset points",
        fontsize=8,
        color=INK_2,
    )
    ax.set_xscale("log")
    ax.set_xlabel("cost per board read (USD, log scale)")
    ax.set_ylabel("Score")
    ax.set_ylim(0.6, 0.96)
    ax.grid(True, color=GRID, lw=0.8)
    ax.xaxis.set_major_formatter(mpl.ticker.FuncFormatter(lambda v, _: f"${v:g}"))
    handles = [
        plt.Line2D([], [], ls="", marker="o", color=c, label=m)
        for c, m in zip(MODEL_COLORS, MODELS, strict=True)
    ]
    handles += [
        plt.Line2D([], [], ls="", marker=mk, color=INK_2, label=f"{e} effort")
        for mk, e in zip(EFFORT_MARKERS, EFFORTS, strict=True)
    ]
    ax.legend(handles=handles, frameon=False, fontsize=9, loc="lower right", ncol=2)
    ax.set_title(
        "Accuracy against cost: every model × effort pair",
        loc="left",
        fontsize=12,
        fontweight="bold",
    )
    fig.savefig(OUT / "grid_cost_vs_score.png")
    plt.close(fig)


def _grid_axes(ax: plt.Axes) -> None:
    ax.set_xticks(range(3), [f"{e}" for e in EFFORTS])
    ax.set_yticks(range(3), MODELS)
    ax.set_xlabel("effort")
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_xticks(np.arange(-0.5, 3), minor=True)
    ax.set_yticks(np.arange(-0.5, 3), minor=True)
    ax.grid(which="minor", color="white", lw=3)
    ax.tick_params(which="minor", length=0)


def escalation_chart() -> None:
    names = [
        "model\n(Opus re-reads all)",
        "effort\n(Haiku re-reads at high)",
        "region\n(Opus re-reads tagged cells)",
    ]
    # docs/escalation.md, eval-live run 49004273503 (50 synthetic + 1 real board, 4 escalate).
    extra = [0.0570, 0.0025, 0.0247]
    fixed = [1, 1, 0]
    # Demo run 20261218-1428, segment 5: one messy real board, escalation forced.
    demo_cost = [0.368, 0.0152, 0.0855]
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.4), sharey=True)
    y = np.arange(3)[::-1]
    for ax, vals, title, fmt in (
        (axes[0], extra, "Extra cost per escalation\n51 eval boards", "${:.4f}"),
        (axes[1], fixed, "Escalated boards fixed (of 4)\n51 eval boards", "{}"),
        (axes[2], demo_cost, "Cost of the whole reading\none messy real board", "${:.3f}"),
    ):
        ax.barh(y, vals, color=[BLUE, ORANGE, AQUA], height=0.55)
        for yy, v in zip(y, vals, strict=True):
            ax.text(v, yy, "  " + fmt.format(v), va="center", fontsize=10, color=INK)
        ax.set_title(title, loc="left", fontsize=11, fontweight="bold")
        ax.set_xticks([])
        ax.spines["bottom"].set_visible(False)
        ax.set_xlim(0, max(vals) * 1.45 if max(vals) else 1)
    axes[0].set_yticks(y, names)
    axes[0].tick_params(length=0)
    axes[1].set_xlim(0, 4)
    fig.tight_layout()
    fig.savefig(OUT / "escalation_strategies.png")
    plt.close(fig)


# ------------------------------------------------------------------ image helpers


def _fit(im: Image.Image, w: int, h: int, bg: str = "white") -> Image.Image:
    im = im.copy()
    im.thumbnail((w, h), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), bg)
    canvas.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
    return canvas


def _bgr_to_pil(a: np.ndarray) -> Image.Image:
    return Image.fromarray(cv2.cvtColor(a, cv2.COLOR_BGR2RGB))


def _cam(a: np.ndarray) -> Image.Image:
    """A camera frame without its top fifth, so whoever is writing stays out of shot."""
    h = a.shape[0]
    return _bgr_to_pil(a[int(h * 0.23) : int(h * 0.86)])


def _arrow(d: ImageDraw.ImageDraw, x0: int, x1: int, y: int, color: str = INK_2) -> None:
    d.line([(x0, y), (x1 - 14, y)], fill=color, width=5)
    d.polygon([(x1, y), (x1 - 18, y - 11), (x1 - 18, y + 11)], fill=color)


def _change_mask(before: np.ndarray, after: np.ndarray) -> tuple[np.ndarray, tuple[int, ...]]:
    """Pixels that changed between two still frames, drawn on the after frame (red)."""
    g = [cv2.GaussianBlur(cv2.cvtColor(x, cv2.COLOR_BGR2GRAY), (5, 5), 0) for x in (before, after)]
    m = (cv2.absdiff(g[0], g[1]) > 25).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    out = (after * 0.45 + 255 * 0.55).astype(np.uint8)  # fade the unchanged board
    out[m > 0] = (40, 40, 220)
    ys, xs = np.nonzero(m)
    box = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    cv2.rectangle(out, (box[0] - 30, box[1] - 30), (box[2] + 30, box[3] + 30), (40, 40, 220), 6)
    return out, box


def _calendar_crop(path: Path) -> Image.Image:
    # Month grid only: drops the browser bar, the sidebar (account and calendar names) and
    # the right-hand app rail. Fractions of a 2096x1400 month-view screenshot.
    im = Image.open(path).convert("RGB")
    w, h = im.size
    return im.crop((int(0.126 * w), int(0.107 * h), int(0.966 * w), int(0.986 * h)))


def _text_panel(lines: list[tuple[str, str]], w: int, h: int, size: int = 26) -> Image.Image:
    im = Image.new("RGB", (w, h), "#f7f7f7")
    d = ImageDraw.Draw(im)
    f = _mono(size)
    y = 30
    for text, color in lines:
        d.text((28, y), text, font=f, fill=color)
        y += int(size * 1.55)
    return im


# ------------------------------------------------------------------ composites


def hero(calendar: Path) -> None:
    board = Image.open(TEST_CASE).convert("RGB")
    # test_case_1 rows Nov 29 .. Jan 2, the weeks the calendar screenshot shows.
    board = board.crop((0, 598, 975, 1288))
    cal = _calendar_crop(calendar)
    h = 760
    board = board.resize((int(board.width * h / board.height), h), Image.LANCZOS)
    cal = cal.resize((int(cal.width * h / cal.height), h), Image.LANCZOS)
    gap = 170
    canvas = Image.new("RGB", (board.width + gap + cal.width, h + 70), "white")
    canvas.paste(board, (0, 70))
    canvas.paste(cal, (board.width + gap, 70))
    d = ImageDraw.Draw(canvas)
    f = _font(30, "SemiBold")
    d.text((0, 12), "The whiteboard", font=f, fill=INK)
    d.text((board.width + gap, 12), "Google Calendar, written by wbcal", font=f, fill=INK)
    mid = 70 + h // 2
    _arrow(d, board.width + 25, board.width + gap - 25, mid, BLUE)
    small = _font(20, "Medium")
    d.text((board.width + 20, mid - 52), "Claude reads", font=small, fill=INK_2)
    d.text((board.width + 26, mid + 22), "code syncs", font=small, fill=INK_2)
    canvas.save(OUT / "hero.jpg", quality=85, optimize=True)


def pipeline(demo: Path, calendar: Path) -> None:
    take = demo / "takes" / "01-add"
    frames = sorted(take.glob("*.jpg"))
    before, after = cv2.imread(str(frames[0])), cv2.imread(str(frames[-1]))
    walking = cv2.imread(str(frames[12]))  # someone adds a sticky note
    mask, box = _change_mask(before, after)
    extract = next((demo / "04-extraction" / "01-add").glob("*_extract"))
    sent = Image.open(extract / "sent_to_claude.jpg").convert("RGB")
    overlay = Image.open(extract / "overlay.png").convert("RGB")
    reading = json.loads((extract / "reading.json").read_text())
    dentist = next(e for e in reading["events"] if e["title"] == "Dentist")

    pw, ph = 520, 700
    title_h, cap_h = 70, 80
    panels: list[tuple[str, str, Image.Image]] = []
    panels.append(("1  Camera", "Pi webcam, 2 frames/s", _fit(_cam(walking), pw, ph)))
    panels.append(
        ("2  Change detection", "OpenCV: only the new note changed", _fit(_cam(mask), pw, ph))
    )
    panels.append(("3  Board crop", "Hand-picked corners, deskewed", _fit(sent, pw, ph)))
    # Claude's reading: zoom on the Dec 20-26 week of the overlay, plus the JSON for the note.
    ow, oh = overlay.size
    zoom = overlay.crop((0, int(oh * 0.58), int(ow * 0.42), int(oh * 0.86)))
    zoom = _fit(zoom, pw, 380)
    js = {k: dentist[k] for k in ("title", "start_date", "start_time_text", "legibility", "medium")}
    js_lines = [("{", INK)] + [(f'  "{k}": {json.dumps(v)},', INK) for k, v in js.items()]
    js_lines += [("}", INK)]
    jpanel = _text_panel(js_lines, pw, ph - 380, size=18)
    claude = Image.new("RGB", (pw, ph), "white")
    claude.paste(zoom, (0, 0))
    claude.paste(jpanel, (0, 380))
    panels.append(("4  Claude reads", "Haiku 5.5 → WhiteboardReading, $0.007", claude))
    plan = [
        ("ChangePlan (owned events only)", INK),
        ("", INK),
        ("+ create  Dec 22 15:30  Dentist", GREEN),
        ("~ update  Dec 5  Prescott Tree", ORANGE),
        ("- delete  Dec 13 Host the guys", RED),
        ("+ create  Dec 13 Host the gals", GREEN),
        ("  ...", INK_2),
        ("", INK),
        ("7 create · 7 update · 4 delete", INK),
        ("13 unchanged", INK),
        ("", INK),
        ("guards: mass delete? no", INK_2),
        ("        empty reading? no", INK_2),
    ]
    panels.append(
        ("5  Diff engine", "Deterministic code, not the model", _text_panel(plan, pw, ph, size=21))
    )
    cal = _calendar_crop(calendar)
    cw, chh = cal.size
    cal = cal.crop((0, int(chh * 0.6), int(cw * 2 / 7), chh))  # Dec 20-28, Sun-Mon
    panels.append(("6  Google Calendar", "Tagged events on a calendar you pick", _fit(cal, pw, ph)))

    gap = 70
    W = 3 * pw + 2 * gap
    H = 2 * (title_h + ph + cap_h) + 40
    canvas = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(canvas)
    ft, fc = _font(30, "SemiBold"), _font(21)
    for k, (title, cap, im) in enumerate(panels):
        r, c = divmod(k, 3)
        x = c * (pw + gap)
        y = r * (title_h + ph + cap_h + 40)
        d.text((x, y + 18), title, font=ft, fill=INK)
        canvas.paste(im, (x, y + title_h))
        d.rectangle((x, y + title_h, x + pw - 1, y + title_h + ph - 1), outline=GRID, width=2)
        d.text((x, y + title_h + ph + 14), cap, font=fc, fill=INK_2)
        if c < 2:
            _arrow(d, x + pw + 10, x + pw + gap - 10, y + title_h + ph // 2)
    del box
    canvas = canvas.resize((W * 2 // 3, H * 2 // 3), Image.LANCZOS)
    canvas.save(OUT / "pipeline.jpg", quality=84, optimize=True)


def change_detection(demo: Path) -> None:
    take = demo / "takes" / "01-add"
    frames = sorted(take.glob("*.jpg"))
    before, after = cv2.imread(str(frames[0])), cv2.imread(str(frames[-1]))
    mask, (x0, y0, x1, y1) = _change_mask(before, after)
    pad = 260
    crop = (
        max(0, x0 - pad),
        max(0, y0 - pad),
        min(after.shape[1], x1 + pad),
        min(after.shape[0], y1 + pad),
    )
    tiles = [_bgr_to_pil(a[crop[1] : crop[3], crop[0] : crop[2]]) for a in (before, after, mask)]
    tiles = [_fit(t, 360, 360) for t in tiles]
    chart = Image.open(demo / "03-change-detection" / "01-add" / "detector.png").convert("RGB")
    chart = _fit(chart, 1150, 430)
    canvas = Image.new("RGB", (1150, 60 + 360 + 50 + 450), "white")
    d = ImageDraw.Draw(canvas)
    f = _font(24, "SemiBold")
    for k, (t, label) in enumerate(
        zip(tiles, ["Before", "After (person gone)", "Changed pixels"], strict=True)
    ):
        x = k * 395
        d.text((x, 18), label, font=f, fill=INK)
        canvas.paste(t, (x, 60))
    d.text(
        (0, 440),
        "Detector over the take: motion, wait for 15 s of stillness, then one read",
        font=f,
        fill=INK,
    )
    canvas.paste(chart, (0, 480))
    canvas.save(OUT / "change_detection.jpg", quality=85, optimize=True)


def filters_figure() -> None:
    img = cv2.imread(str(TEST_CASE))
    crop = img[470:880, 540:960]  # faint Thanksgiving and a light-marker cell
    tuned = ImageFilters(flatten_background=4.0, clahe=2.0, gamma=1.4, saturation=1.3)
    out = apply_filters(crop, tuned)
    a, b = _bgr_to_pil(crop), _bgr_to_pil(out)
    canvas = Image.new("RGB", (a.width * 2 + 30, a.height + 60), "white")
    d = ImageDraw.Draw(canvas)
    f = _font(22, "SemiBold")
    d.text((0, 16), "As captured", font=f, fill=INK)
    d.text((a.width + 30, 16), "Filtered (example settings)", font=f, fill=INK)
    canvas.paste(a, (0, 60))
    canvas.paste(b, (a.width + 30, 60))
    canvas.save(OUT / "image_filters.jpg", quality=85, optimize=True)


def demo_gif(demo: Path) -> None:
    """Board edit -> detector -> Claude -> plan -> calendar, about 25 s."""
    take = demo / "takes" / "01-add"
    frames = sorted(take.glob("*.jpg"))
    csv = (demo / "03-change-detection" / "01-add" / "detector.csv").read_text().splitlines()[1:]
    states = [row.split(",") for row in csv]
    extract = next((demo / "04-extraction" / "01-add").glob("*_extract"))
    overlay = Image.open(extract / "overlay.png").convert("RGB")
    W, H = 640, 420
    cam_w = 250
    fb, fs, fm = _font(23, "SemiBold"), _font(16), _mono(16)
    out: list[Image.Image] = []
    durations: list[int] = []

    def frame(
        cam: Image.Image, title: str, lines: list[tuple[str, str]], right: Image.Image | None = None
    ) -> Image.Image:
        im = Image.new("RGB", (W, H), "white")
        im.paste(_fit(cam, cam_w, H), (0, 0))
        d = ImageDraw.Draw(im)
        d.text((cam_w + 24, 18), title, font=fb, fill=INK)
        y = 62
        for text, color in lines:
            d.text((cam_w + 24, y), text, font=fs, fill=color)
            y += 24
        if right is not None:
            im.paste(_fit(right, W - cam_w - 24, H - y - 16), (cam_w + 12, y + 8))
        return im

    still_needed = 15.0
    for k in [*range(0, 44, 3), 44, 47]:  # 0-24 s of the take, about 6x
        t, reason, fire, _c, motion, _o, still = states[k]
        cam = _cam(cv2.imread(str(frames[k])))
        state = {
            "motion": "someone at the board",
            "settling": "board is still",
            "initial": "still for 15 s: READ",
            "no_change": "read sent",
        }.get(reason, reason)
        bar = min(float(still) / still_needed, 1.0)
        im = frame(
            cam,
            "1. Watch the board",
            [
                (f"t = {float(t):4.1f} s   {state}", INK),
                (f"motion {float(motion):.1f}% of board", INK_2),
                (f"still for {float(still):.1f} s of {still_needed:.0f} s", INK_2),
            ],
        )
        d = ImageDraw.Draw(im)
        x0, y0 = cam_w + 24, 150
        d.rounded_rectangle((x0, y0, x0 + 340, y0 + 16), 8, fill="#efefef")
        if bar > 0:
            d.rounded_rectangle(
                (x0, y0, x0 + int(340 * bar), y0 + 16), 8, fill=GREEN if fire == "1" else BLUE
            )
        d.text((cam_w + 24, 190), "No Claude call while anyone moves.", font=fs, fill=INK_2)
        d.text((cam_w + 24, 214), "One call per real edit.", font=fs, fill=INK_2)
        out.append(im)
        durations.append(330)
    durations[-1] = 1200

    last = _cam(cv2.imread(str(frames[-1])))
    mask, _ = _change_mask(cv2.imread(str(frames[0])), cv2.imread(str(frames[-1])))
    out.append(
        frame(
            _cam(mask),
            "2. What changed",
            [
                ("One sticky note, 0.08% of the frame", INK),
                ("Send the board crop to Claude", INK_2),
            ],
        )
    )
    durations.append(2200)
    ow, oh = overlay.size
    zoom = overlay.crop((0, int(oh * 0.675), int(ow * 0.62), int(oh * 0.775)))
    out.append(
        frame(
            last,
            "3. Claude reads the board",
            [
                ("Haiku 5.5, structured output", INK),
                ("27 events · 50 s · $0.007", INK_2),
            ],
            zoom,
        )
    )
    durations.append(3500)
    plan = _text_panel(
        [
            ('{"title": "Dentist",', INK),
            (' "start_date": "2026-12-22",', INK),
            (' "start_time_text": "3:30pm",', INK),
            (' "legibility": "clear"}', INK),
            ("", INK),
            ("+ create  Tue Dec 22  3:30-4:30 PM", GREEN),
            ("          Dentist", GREEN),
        ],
        W - cam_w - 24,
        230,
        size=14,
    )
    out.append(
        frame(
            last,
            "4. Code decides the change",
            [
                ("Diff against events wbcal owns", INK),
                ("Guards: no mass delete, not empty", INK_2),
            ],
            plan,
        )
    )
    durations.append(3500)
    card = Image.new("RGB", (W - cam_w - 40, 170), "white")
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((0, 10, card.width - 1, 150), 12, fill="#ad1457")
    d.text((20, 30), "Dentist", font=_font(28, "SemiBold"), fill="white")
    d.text((20, 72), "Tuesday, December 22", font=fs, fill="white")
    d.text((20, 102), "3:30 - 4:30 PM · Whiteboard calendar", font=fs, fill="white")
    out.append(
        frame(
            last,
            "5. Google Calendar",
            [
                ("Created on the Whiteboard calendar", INK),
                ("~1 min from marker to phone", INK_2),
            ],
            card,
        )
    )
    durations.append(3500)
    del fm

    pal = [im.convert("P", palette=Image.ADAPTIVE, colors=64) for im in out]
    pal[0].save(
        OUT / "demo.gif",
        save_all=True,
        append_images=pal[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=1,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", type=Path, help="folder made by `wbcal demo`, with takes/")
    ap.add_argument("--calendar", type=Path, help="Google Calendar month-view screenshot")
    ap.add_argument("--only", choices=["charts", "images", "gif"])
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    _style()
    if args.only in (None, "charts"):
        heatmaps()
        escalation_chart()
        filters_figure()
    if args.only in (None, "images"):
        if not (args.demo and args.calendar):
            ap.error("images need --demo and --calendar")
        hero(args.calendar)
        pipeline(args.demo, args.calendar)
        change_detection(args.demo)
    if args.only in (None, "gif"):
        if not args.demo:
            ap.error("the gif needs --demo")
        demo_gif(args.demo)


if __name__ == "__main__":
    main()
