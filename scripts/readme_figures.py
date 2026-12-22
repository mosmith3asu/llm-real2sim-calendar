# ruff: noqa: RUF001  (typographic minus and times signs in chart labels)
"""Draw the figures in README.md and save them to docs/images/.

Run from the repository root (matplotlib is not a project dependency, so ``--with`` adds it):

    uv run --with matplotlib python scripts/readme_figures.py \
        --demo demo_materials/20261221-1621 --env-file .env --calendar calendar_screenshot.png

``--demo`` is a folder made by ``wbcal demo`` (with its ``takes/`` frames), ``--env-file`` the
settings it was recorded with (the board corners matter), and ``--calendar`` a screenshot of the
synced Google Calendar month view. Leave out ``--calendar`` to keep the current hero image. The
charts only need the numbers below, so ``--only charts`` redraws them without any of these. Every
number comes from an eval report in docs/evals/ or a demo run; the source is named next to it.

The diagrams (overview, reading_check, contract, escalation) and demo.webp are stills and clips
from the demo video, not drawn here.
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

from wbcal.config import Settings
from wbcal.vision.board import resolve_region
from wbcal.vision.detector import (
    ChangeDetector,
    Decision,
    Reason,
    align_reference,
    normalize_board,
    params_from_settings,
)
from wbcal.vision.filters import ImageFilters, apply_filters
from wbcal.vision.frames import Frame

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


# docs/evals/2026-12-22-tiers-extract_v2.md (eval-live run 50983787319): 52 boards, 402 events,
# Haiku 5.5 medium fast, Opus 5.6 medium strong. Name, detail, cost per board, Score, colour,
# label offset in points and its alignment.
EVAL_MODES = [
    ("Haiku only", "medium effort", 0.0025, 0.881, INK_2, (-8, 12), "right"),
    ("Effort escalation", "Haiku again, high effort", 0.0029, 0.876, ORANGE, (4, -34), "left"),
    ("Region escalation", "Opus on the tagged cells", 0.0054, 0.881, AQUA, (12, -8), "left"),
    ("Model escalation", "Opus re-reads the board", 0.0094, 0.903, BLUE, (-8, 14), "right"),
    ("Opus only", "medium effort", 0.0604, 0.948, INK, (-14, -4), "right"),
]


def modes_chart() -> None:
    fig, ax = plt.subplots(figsize=(8.4, 4.4))
    front = [m for m in EVAL_MODES if m[0] in ("Haiku only", "Model escalation", "Opus only")]
    ax.plot([m[2] for m in front], [m[3] for m in front], color="#c4c4c4", lw=2, zorder=1)
    for name, detail, cost, value, color, offset, align in EVAL_MODES:
        ax.scatter(cost, value, s=110, color=color, edgecolor="white", linewidth=1.5, zorder=3)
        ax.annotate(
            f"{name}\n{value:.3f} · {cost * 100:.2f}¢ · {detail}",
            (cost, value),
            xytext=offset,
            textcoords="offset points",
            ha=align,
            fontsize=9,
            color=INK,
        )
    ax.set_xscale("log")
    ax.set_xlim(0.0006, 0.1)
    ax.set_ylim(0.86, 0.96)
    ax.set_xlabel("cost per board (log scale)")
    ax.set_ylabel("Score")
    ax.xaxis.set_major_formatter(mpl.ticker.FuncFormatter(lambda v, _: f"{v * 100:g}¢"))
    ax.grid(True, color=GRID, lw=0.8)
    ax.set_title("Accuracy against cost, 52 boards", loc="left", fontsize=12, fontweight="bold")
    fig.text(
        0.0,
        -0.03,
        "Haiku 5.5 and Opus 5.6, medium effort. Grey line: nothing is both cheaper and better.",
        fontsize=8,
        color=INK_2,
    )
    fig.savefig(OUT / "eval_cost_vs_score.png")
    plt.close(fig)


def escalation_chart() -> None:
    names = [
        "model\n(Opus re-reads all)",
        "effort\n(Haiku re-reads at high)",
        "region\n(Opus re-reads tagged cells)",
    ]
    # Same report, "Escalation strategies" table: the 5 boards that escalated.
    extra = [0.0722, 0.0040, 0.0299]
    f1_change = [0.990 - 0.939, 0.928 - 0.939, 0.0]
    # Demo run 20261221-1848, segment 5: one messy real board, escalation forced.
    demo_cost = [0.185, 0.019, 0.086]
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.4), sharey=True)
    y = np.arange(3)[::-1]
    for ax, vals, title, fmt in (
        (axes[0], extra, "Extra cost per escalation\n5 escalated boards", "${:.4f}"),
        (axes[1], f1_change, "Change in F1 after the re-read\nsame 5 boards", "{:+.3f}"),
        (axes[2], demo_cost, "Cost of both reads together\none messy real board", "${:.3f}"),
    ):
        ax.barh(y, vals, color=[BLUE, ORANGE, AQUA], height=0.55)
        for yy, v in zip(y, vals, strict=True):
            ax.text(max(v, 0), yy, "  " + fmt.format(v), va="center", fontsize=10, color=INK)
        ax.set_title(title, loc="left", fontsize=11, fontweight="bold")
        ax.set_xticks([])
        ax.spines["bottom"].set_visible(False)
        ax.set_xlim(min(0, *vals) * 1.1, max(vals) * 1.45)
    axes[1].axvline(0, color=GRID, lw=1)
    axes[0].set_yticks(y, names)
    axes[0].tick_params(length=0)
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


@dataclass(frozen=True)
class Take:
    """One `wbcal demo` take, run through the real change detector."""

    frames: list[Path]
    decisions: list[Decision]
    threshold: int
    before: int  # last still frame before the edit
    fired: int  # the frame whose read was sent for the edit


def detect_take(folder: Path, env_file: Path) -> Take:
    settings = Settings(_env_file=env_file)
    frames = sorted(folder.glob("*.jpg"))
    first = cv2.imread(str(frames[0]))
    params = params_from_settings(settings)
    detector = ChangeDetector(
        params, resolve_region(first, settings.board_crop, settings.board_corners)
    )
    decisions = [
        detector.update(Frame(image=cv2.imread(str(p)), timestamp=i * 0.5, index=i))
        for i, p in enumerate(frames)
    ]
    fired = next(i for i, d in enumerate(decisions) if d.reason is Reason.CHANGE)
    before = next(i for i, d in enumerate(decisions) if d.reason is Reason.INITIAL)
    return Take(frames, decisions, params.pixel_threshold, before, fired)


def _tint(board: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """The board faded, with the changed pixels in red."""
    out = (board * 0.45 + 255 * 0.55).astype(np.uint8)
    out[mask > 0] = (40, 40, 220)
    return out


def _calendar_panel(lines: list[str], w: int, h: int) -> Image.Image:
    """Sunday to Wednesday of two December weeks, drawn from the run's saved calendar."""
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    cw, ch = w / 4, (h - 50) / 2
    for c, name in enumerate(("SUN", "MON", "TUE", "WED")):
        d.text((c * cw + 10, 14), name, font=_font(16), fill=INK_2)
        for r in range(2):
            x, y = c * cw, 50 + r * ch
            d.rectangle((x, y, x + cw, y + ch), outline=GRID, width=2)
            day = 20 + 7 * r + c
            d.text((x + 10, y + 8), str(day), font=_font(18), fill=INK)
            ty = y + 40
            for line in lines:
                if not line.startswith(f"2026-12-{day}"):
                    continue
                when, title = line.split("  ", 1)
                clock = "" if "all day" in when else "3:30 PM\n"
                text, words, cur = clock, title.strip().split(), ""
                for word in words:
                    if len(cur) + len(word) > 11:
                        text += cur.strip() + "\n"
                        cur = ""
                    cur += word + " "
                text += cur.strip()
                n = text.count("\n") + 1
                d.rounded_rectangle((x + 6, ty, x + cw - 6, ty + 14 + 22 * n), 6, fill="#ad1457")
                d.multiline_text((x + 13, ty + 5), text, font=_font(16, "Medium"), fill="white")
                ty += 22 + 22 * n
    return im


def pipeline(demo: Path, take: Take) -> None:
    walking = cv2.imread(str(take.frames[41]))  # the note has just gone up
    decision = take.decisions[take.fired]
    extract = sorted((demo / "04-extraction" / "01-add").glob("*_extract"))[-1]
    sent = Image.open(extract / "sent_to_claude.jpg").convert("RGB")
    overlay = Image.open(extract / "overlay.png").convert("RGB")
    reading = json.loads((extract / "reading.json").read_text())
    dentist = next(e for e in reading["events"] if e["title"] == "Dentist")
    after = (demo / "06-diff-sync" / "01-add" / "calendar_after.txt").read_text().splitlines()

    pw, ph = 520, 700
    title_h, cap_h = 70, 80
    panels: list[tuple[str, str, Image.Image]] = []
    panels.append(("1  Camera", "Pi webcam, 2 frames/s", _fit(_cam(walking), pw, ph)))
    mask = _bgr_to_pil(_tint(decision.board, decision.change_mask))
    panels.append(("2  Change detection", "OpenCV: only the new note changed", _fit(mask, pw, ph)))
    panels.append(("3  Board crop", "Hand-picked corners, deskewed", _fit(sent, pw, ph)))
    # Claude's reading: zoom on the weeks around the note, plus the JSON for the note.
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
    panels.append(("4  Claude reads", "Haiku 5.5 → WhiteboardReading, $0.010", claude))
    # From 06-diff-sync/01-add/run.txt of demo run 20261221-1621.
    plan = [
        ("ChangePlan (owned events only)", INK),
        ("", INK),
        ("+ create  Dec 22 15:30  Dentist", GREEN),
        ("+ create  Nov 26 Thanksgiving", GREEN),
        ("~ update  Jan 2  EOY Party?", ORANGE),
        ("- delete  Biltmore garden lights", RED),
        ("+ create  Botanical Garden Lights", GREEN),
        ("  ...", INK_2),
        ("", INK),
        ("12 create · 4 update · 5 delete", INK),
        ("2 unchanged", INK),
        ("", INK),
        ("guards: mass delete? no", INK_2),
        ("        empty reading? no", INK_2),
    ]
    panels.append(
        ("5  Diff engine", "Python decides, not the model", _text_panel(plan, pw, ph, size=21))
    )
    cal = _calendar_panel(after, pw, ph)
    panels.append(("6  Google Calendar", "Redrawn from the run's saved calendar", cal))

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
    canvas = canvas.resize((W * 2 // 3, H * 2 // 3), Image.LANCZOS)
    canvas.save(OUT / "pipeline.jpg", quality=84, optimize=True)


def change_detection(take: Take) -> None:
    """The same edit measured without and with lining the frames up first (ADR 0013)."""
    before, after = take.decisions[take.before].board, take.decisions[take.fired].board
    reference, current = normalize_board(before), normalize_board(after)
    aligned = align_reference(reference, current)
    if aligned is None:
        raise SystemExit("the frames could not be aligned")
    tiles = [("Before", before), ("After", after)]
    # Raw pixel differences; the detector also grows them a little before measuring the area.
    for label, ref in (("Compared as they are", reference), ("Lined up first", aligned)):
        raw = cv2.absdiff(current, ref) > take.threshold
        clean = cv2.morphologyEx(raw.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        tiles.append((label, _tint(after, clean)))
    w = 380
    h = round(w * before.shape[0] / before.shape[1])
    canvas = Image.new("RGB", (4 * w + 3 * 24, h + 56), "white")
    d = ImageDraw.Draw(canvas)
    for k, (label, tile) in enumerate(tiles):
        x = k * (w + 24)
        d.text((x, 12), label, font=_font(24, "SemiBold"), fill=INK)
        small = cv2.resize(tile, (w, h), interpolation=cv2.INTER_AREA)
        canvas.paste(_bgr_to_pil(small), (x, 56))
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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", type=Path, help="folder made by `wbcal demo`, with takes/")
    ap.add_argument("--calendar", type=Path, help="Google Calendar month-view screenshot")
    ap.add_argument("--env-file", type=Path, default=Path(".env"), help="settings of the run")
    ap.add_argument("--only", choices=["charts", "images"])
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    _style()
    if args.only in (None, "charts"):
        heatmaps()
        modes_chart()
        escalation_chart()
        filters_figure()
    if args.only in (None, "images"):
        if not args.demo:
            ap.error("images need --demo")
        if args.calendar:
            hero(args.calendar)
        take = detect_take(args.demo / "takes" / "01-add", args.env_file)
        pipeline(args.demo, take)
        change_detection(take)


if __name__ == "__main__":
    main()
