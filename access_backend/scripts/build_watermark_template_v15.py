"""Build the V15 event photo watermark template (footer-only design).

Inputs (read-only):
  app/watermark_assets/source/access_official_logo.jpg   official ACCESS seal
  app/watermark_assets/source/ustp_logo_official.png     official USTP logo

Output:
  app/watermark_assets/fixed_template_v15.png  (1672x941 RGBA)

Layout (template pixels):
  - y < FOOTER_TOP_MIN: alpha 0 (photo shows through, no header of any kind).
  - USTP strip (top-left): USTP logo | ADVANCING A SUSTAINABLE FUTURE |
    ONE CENTURY / ONE VISION ONE USTP.
  - Main row: official ACCESS seal, gold divider, ACCESS wordmark, white
    divider, empty caption zone (captions are rendered at runtime).
  - Right: gold swoosh and blue building artwork, left empty for the runtime
    WatermarkLogo badges.

The ACCESS seal is the official file, circle-masked and downscaled only (no
redraw). The USTP logo is the official file with its navy ink reversed to white
for the navy strip. Waves, building and the One Century mark are drawn here.

Usage:
  python scripts/build_watermark_template_v15.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "app" / "watermark_assets"
ACCESS_LOGO_PATH = ASSETS / "source" / "access_official_logo.jpg"
USTP_LOGO_PATH = ASSETS / "source" / "ustp_logo_official.png"
OUT_PATH = ASSETS / "fixed_template_v15.png"

W, H = 1672, 941
SS = 3
SLAB_TOP = 680

# Outer top edge of the footer (strip on the left, main row in the middle,
# rising wave on the right).
STRIP_TOP = 686
STRIP_END_X = 740
MID_TOP = 752
RIGHT_TOP = 708

GOLD_DIVIDER_X = 219
SEAL_D = 112
SEAL_CX, SEAL_CY = GOLD_DIVIDER_X - 22 - (SEAL_D + 8) // 2, 858

FONT_DIR = Path("C:/Windows/Fonts")
FONT_BOLD = ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
FONT_SEMI = ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
FONT_REG = ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
FONT_LIGHT = ["segoeuil.ttf", "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]

NAVY_TOP = np.array([13, 31, 86], dtype=np.float64)
NAVY_BOT = np.array([5, 16, 54], dtype=np.float64)
ROYAL_A = np.array([0, 72, 205], dtype=np.float64)
ROYAL_B = np.array([30, 118, 245], dtype=np.float64)
GOLD_A = np.array([255, 208, 64], dtype=np.float64)
GOLD_B = np.array([226, 152, 12], dtype=np.float64)


def _font(names: list[str], size: int) -> ImageFont.FreeTypeFont:
    for name in names:
        for base in (FONT_DIR, Path("/usr/share/fonts/truetype/dejavu")):
            try:
                return ImageFont.truetype(str(base / name), size)
            except OSError:
                continue
    raise SystemExit(f"No usable font among {names}")


def _smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def top_edge(x: np.ndarray) -> np.ndarray:
    down = _smooth((x - STRIP_END_X) / 90.0)
    up = _smooth((x - 1120.0) / 552.0)
    return STRIP_TOP + (MID_TOP - STRIP_TOP) * down - (MID_TOP - RIGHT_TOP) * up


def band_top(x: np.ndarray) -> np.ndarray:
    """Top of the royal-blue band: under the strip on the left, hugging the edge after."""
    under_strip = 768.0 - 4.0 * _smooth(x / 700.0)
    k = _smooth((x - 760.0) / 110.0)
    return under_strip * (1 - k) + (top_edge(x) + 1.0) * k


def gold_curve(x: np.ndarray) -> np.ndarray:
    t = np.clip((x - 1060.0) / 612.0, 0.0, 1.0)
    return 941.0 + 14.0 - 225.0 * np.sin(np.pi / 2 * t) ** 0.9


def _mix(a: np.ndarray, b: np.ndarray, t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)[..., None]
    return a * (1 - t) + b * t


def _paint(rgb: np.ndarray, mask: np.ndarray, color: np.ndarray) -> None:
    m = np.clip(mask, 0.0, 1.0)[..., None]
    rgb[:] = rgb * (1 - m) + color * m


def _building(X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Blue grid facade with simple perspective (columns widen to the right)."""
    x0, x1 = 1060.0, 1672.0
    u = np.clip((X - x0) / (x1 - x0), 0.0, 1.0)
    # Column spacing grows from s0 to s1 across the facade; column count is the
    # integral of 1/spacing so every column is a full window.
    s0, s1 = 16.0, 46.0
    spacing = s0 + (s1 - s0) * u
    n_cols = (x1 - x0) / (s1 - s0) * np.log(spacing / s0)
    col_phase = n_cols % 1.0
    scale = spacing / s1
    horizon = 690.0
    row_h = 36.0
    yy = horizon + (Y - horizon) / np.maximum(scale, 0.2)
    row_phase = (yy % row_h) / row_h

    frame_x = (col_phase < 0.16) | (col_phase > 0.94)
    frame_y = (row_phase < 0.14) | (row_phase > 0.95)
    frame = frame_x | frame_y

    facade = _mix(np.array([14, 70, 190.0]), np.array([38, 128, 250.0]), u * 0.8 + (941 - Y) / 600)
    pane = _mix(np.array([6, 44, 140.0]), np.array([18, 88, 210.0]), row_phase * 0.6 + u * 0.4)
    out = np.where(frame[..., None], facade, pane)
    # Soft fade toward the swoosh so the facade reads as background art.
    fade = _smooth((X - 1080.0) / 260.0)[..., None]
    navy = _mix(NAVY_TOP, NAVY_BOT, (Y - 760) / 180)
    return navy * (1 - 0.9 * fade) + out * (0.9 * fade)


def build_background() -> np.ndarray:
    rows = (H - SLAB_TOP) * SS
    cols = W * SS
    ys = SLAB_TOP + (np.arange(rows) + 0.5) / SS
    xs = (np.arange(cols) + 0.5) / SS
    X, Y = np.meshgrid(xs, ys)

    t_edge = top_edge(X)
    alpha = (Y >= t_edge).astype(np.float64)

    rgb = _mix(NAVY_TOP, NAVY_BOT, (Y - 690.0) / 250.0)

    # Strip: slightly lighter navy above the band on the left.
    b_top = band_top(X)
    strip = (Y < b_top - 3) & (X < 900)
    strip_rgb = _mix(np.array([16, 38, 102.0]), np.array([10, 28, 80.0]), (Y - 686) / 80)
    rgb[strip] = strip_rgb[strip]

    # Gold hairline under the strip, fading out where the strip ends.
    gold_line = (np.abs(Y - (b_top - 1.5)) < 1.6) * (1 - _smooth((X - 700.0) / 160.0))
    _paint(rgb, gold_line, GOLD_A)

    # Royal-blue band.
    thick = 13.0 + 5.0 * _smooth((X - 600.0) / 600.0)
    band = (Y >= b_top) & (Y < b_top + thick)
    _paint(rgb, band * 1.0, _mix(ROYAL_A, ROYAL_B, X / W))
    band_hi = (Y >= b_top) & (Y < b_top + 2.0)
    _paint(rgb, band_hi * 0.6, np.array([110, 175, 255.0]))

    # Gold crescent at the left edge of the main row.
    d1 = np.hypot(X + 70.0, Y - 828.0)
    d2 = np.hypot(X + 96.0, Y - 836.0)
    crescent = (d1 < 128.0) & (d2 >= 128.0) & (Y > b_top + thick)
    _paint(rgb, crescent * 1.0, _mix(GOLD_A, GOLD_B, (Y - 780) / 110))

    # Bottom royal wave under the caption zone.
    bottom_top = 941.0 - 16.0 * _smooth((X - 140.0) / 380.0) - 5.0 * np.sin(X / 160.0)
    bottom = (Y >= bottom_top) & (X > 120)
    _paint(rgb, bottom * 1.0, _mix(ROYAL_A, ROYAL_B, (X - 120) / 1100))

    # Right side: building below the gold swoosh, royal blue just above it.
    g = gold_curve(X)
    right = X > 1040
    building = right & (Y > g + 8.0)
    rgb[building] = _building(X, Y)[building]
    above = right & (Y < g - 7.0) & (Y > g - 30.0)
    _paint(rgb, above * _smooth((X - 1080.0) / 140.0), _mix(ROYAL_A, ROYAL_B, (X - 1080) / 600))
    gold = right & (np.abs(Y - g) <= 7.5)
    _paint(rgb, gold * 1.0, _mix(GOLD_A, GOLD_B, (np.abs(Y - g)) / 7.5))

    rgba = np.concatenate([rgb, alpha[..., None] * 255.0], axis=2)
    img = Image.fromarray(np.clip(np.rint(rgba), 0, 255).astype(np.uint8), "RGBA")
    out = np.asarray(img.resize((W, H - SLAB_TOP), Image.Resampling.LANCZOS)).copy()
    # Resampling ringing: snap near-opaque / near-clear alpha, and keep the photo
    # area above the flat strip top fully clear.
    alpha = out[:, :, 3]
    alpha[alpha >= 248] = 255
    out[alpha <= 6] = 0
    out[: STRIP_TOP - SLAB_TOP, :, :] = 0
    return out


def access_seal(diameter: int) -> Image.Image:
    src = Image.open(ACCESS_LOGO_PATH).convert("RGB")
    a = np.asarray(src).astype(int)
    ys, xs = np.where(a.min(axis=2) < 215)
    cx = (xs.min() + xs.max()) / 2.0
    cy = (ys.min() + ys.max()) / 2.0
    r = float(np.hypot(xs - cx, ys - cy).max()) + 10.0
    size = int(round(2 * r))
    left, top = int(round(cx - r)), int(round(cy - r))
    crop = src.crop((left, top, left + size, top + size)).convert("RGBA")
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    crop.putalpha(mask.resize((size, size), Image.Resampling.LANCZOS))
    return crop.resize((diameter, diameter), Image.Resampling.LANCZOS)


def ustp_reversed(height: int) -> Image.Image:
    src = Image.open(USTP_LOGO_PATH).convert("RGBA")
    a = np.asarray(src).astype(np.float64)
    rgb, alpha = a[..., :3], a[..., 3]
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    gold = (r > 150) & (g > 90) & (b < 120) & (r - b > 80)
    ink = (alpha > 0) & ~gold
    rgb[ink] = 255.0
    out = Image.fromarray(np.concatenate([rgb, alpha[..., None]], axis=2).astype(np.uint8), "RGBA")
    out = out.crop(out.getbbox())
    w = max(1, round(out.width * height / out.height))
    return out.resize((w, height), Image.Resampling.LANCZOS)


def one_century_mark(draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
    white = (255, 255, 255, 255)
    gold = (255, 196, 40, 255)
    pts = [(0, 14), (14, 2), (28, 14), (42, 2), (56, 14), (70, 2), (84, 14),
           (98, 2), (112, 14), (126, 2), (140, 14)]
    lower = [(28, 14), (42, 24), (56, 14), (84, 14), (98, 24), (112, 14)]
    pts = [(x + px, y + py) for px, py in pts]
    lower = [(x + px, y + py) for px, py in lower]
    draw.line(pts, fill=white, width=2)
    draw.line(lower[:3], fill=white, width=2)
    draw.line(lower[3:], fill=white, width=2)
    for px, py in pts + lower:
        draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=white)
    ax, ay = pts[-1]
    draw.line((ax, ay, ax + 18, ay - 14), fill=gold, width=2)
    draw.polygon([(ax + 22, ay - 17), (ax + 12, ay - 15), (ax + 19, ay - 8)], fill=gold)

    f_light = _font(FONT_LIGHT, 19)
    f_bold = _font(FONT_BOLD, 19)
    f_small = _font(FONT_REG, 12)
    f_small_b = _font(FONT_BOLD, 12)
    ty = y + 28
    cx = x
    for text, font in (("ONE ", f_light), ("CENTURY", f_bold)):
        draw.text((cx, ty), text, font=font, fill=white)
        cx += draw.textlength(text, font=font)
    ty += 22
    cx = x
    for text, font in (("ONE ", f_small), ("VISION", f_small_b), (" ONE ", f_small), ("USTP", f_small_b)):
        draw.text((cx, ty), text, font=font, fill=white)
        cx += draw.textlength(text, font=font)


def build() -> Path:
    canvas = np.zeros((H, W, 4), dtype=np.uint8)
    canvas[SLAB_TOP:] = build_background()
    img = Image.fromarray(canvas, "RGBA")
    draw = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    gold = (255, 196, 40, 255)

    # USTP strip.
    ustp = ustp_reversed(60)
    img.alpha_composite(ustp, (48, 696))
    sx = 48 + ustp.width + 26
    draw.line((sx, 702, sx, 752), fill=white, width=2)
    f_strip = _font(FONT_SEMI, 18)
    draw.text((sx + 24, 703), "ADVANCING A", font=f_strip, fill=white)
    draw.text((sx + 24, 727), "SUSTAINABLE FUTURE", font=f_strip, fill=white)
    sx2 = sx + 24 + int(draw.textlength("SUSTAINABLE FUTURE", font=f_strip)) + 28
    draw.line((sx2, 702, sx2, 752), fill=white, width=2)
    one_century_mark(draw, sx2 + 26, 700)

    # Main row: official seal, dividers and ACCESS wordmark.
    rim = SEAL_D + 8
    draw.ellipse(
        (SEAL_CX - rim // 2, SEAL_CY - rim // 2, SEAL_CX + rim // 2, SEAL_CY + rim // 2),
        fill=white,
    )
    seal = access_seal(SEAL_D)
    img.alpha_composite(seal, (SEAL_CX - SEAL_D // 2, SEAL_CY - SEAL_D // 2))
    gx = GOLD_DIVIDER_X
    draw.line((gx, 816, gx, 900), fill=gold, width=3)
    f_word = _font(FONT_BOLD, 52)
    bbox = draw.textbbox((0, 0), "ACCESS", font=f_word)
    tx = gx + 24
    ty = SEAL_CY - (bbox[1] + bbox[3]) // 2
    draw.text((tx, ty), "ACCESS", font=f_word, fill=white)
    wx = tx + (bbox[2] - bbox[0]) + 26
    draw.line((wx, 816, wx, 900), fill=white, width=2)

    img.save(OUT_PATH, format="PNG", optimize=True)
    print(f"caption zone starts after x={wx}")
    return OUT_PATH


if __name__ == "__main__":
    if not ACCESS_LOGO_PATH.is_file() or not USTP_LOGO_PATH.is_file():
        sys.exit("Missing official ACCESS or USTP logo source")
    print(build())
