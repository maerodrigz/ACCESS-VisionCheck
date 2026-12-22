"""Server-side event photo watermarking (Pillow circular logo frames + caption strip).

Display contract
----------------
* Database column ``media_files.file_url`` always stores the **original** upload.
* Database column ``media_files.watermarked_file_url`` stores the **derivative** only.
* Serialized API field ``file_url`` on gallery / event-media / admin media lists is the
  **preferred display URL** (watermarked when status is ``ready``, otherwise original).
  Admin responses also include ``original_file_url`` for explicit "View Original".

USTP upper-left overlay
-----------------------
Every eligible event photo receives a USTP branding panel in the upper-left corner.
The panel shows the official USTP logo (from the seeded watermark asset) beside the
complete school name:

    UNIVERSITY OF SCIENCE AND TECHNOLOGY
    OF SOUTHERN PHILIPPINES

The panel uses a semi-transparent navy backing for readability on any background.
USTP's display name is excluded from the bottom caption org-line to avoid duplication
(ACCESS is always included in both locations).

Caption strip
-------------
When ``compose_watermarked_photo`` receives a ``CaptionInfo`` instance the
function renders a dark navy caption band **below** the logo strip.  The band
shows the event title, formatted date, optional venue and the display names
of every selected organisation logo so no organisation is silently omitted.
Text wraps and scales automatically for both portrait and landscape images.
The strip height is proportional to the image so the original aspect ratio and
pixel dimensions are preserved.
"""

from __future__ import annotations

import json
import logging
import textwrap
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.crud import media as media_crud
from app.crud import watermark as watermark_crud
from app.database import SessionLocal
from app.models.media_constants import MEDIA_CATEGORY_EVENT
from app.models.media_file import MediaFile
from app.models.watermark_constants import (
    PLACEMENT_BOTTOM_CENTER,
    PLACEMENT_BOTTOM_LEFT,
    PLACEMENT_BOTTOM_RIGHT,
    WATERMARK_FAILED,
    WATERMARK_PENDING,
    WATERMARK_READY,
    WATERMARK_SKIPPED,
)

logger = logging.getLogger(__name__)

STALE_PENDING_SECONDS = 300
MAX_RECOVERY_ATTEMPTS = 3

_locks_guard = threading.Lock()
_media_locks: dict[int, threading.Lock] = {}

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageFont = None  # type: ignore
    ImageOps = None  # type: ignore

# ── Caption strip design tokens ───────────────────────────────────────────────
# Navy (#1a2744), gold accent (#c9a84c), white text (#ffffff).
_STRIP_BG = (26, 39, 68, 230)        # dark navy, slight transparency
_ACCENT_COLOR = (201, 168, 76, 255)   # gold
_TEXT_WHITE = (255, 255, 255, 255)
_TEXT_DIM = (200, 210, 230, 255)      # muted white for secondary info
_STRIP_HEIGHT_RATIO = 0.11            # strip height as fraction of image height
_STRIP_MIN_HEIGHT_PX = 48
_STRIP_MAX_HEIGHT_PX = 160
_ACCENT_BAR_RATIO = 0.025             # gold bar at top of strip
_H_PADDING_RATIO = 0.025              # horizontal padding as fraction of image width

# ── USTP upper-left overlay tokens ───────────────────────────────────────────
# Full official school name displayed in two lines next to the USTP logo.
USTP_LINE1 = "UNIVERSITY OF SCIENCE AND TECHNOLOGY"
USTP_LINE2 = "OF SOUTHERN PHILIPPINES"
# Overlay backing: dark navy, 70% opacity — readable on light and dark backgrounds.
_USTP_BACKING = (26, 39, 68, 178)
# Height of the USTP panel as a fraction of the image height.
_USTP_PANEL_RATIO = 0.11
_USTP_PANEL_MIN_H = 48
_USTP_PANEL_MAX_H = 140


# ── Caption data carrier ──────────────────────────────────────────────────────

@dataclass
class CaptionInfo:
    """Event metadata burned into the caption strip.

    ``org_names`` must include "ACCESS" (the mandatory brand) first, followed
    by every selected organisation ``WatermarkLogo.display_name``.  The
    pipeline sets this automatically; callers should not omit ACCESS.
    """
    title: str
    event_date: "date"
    venue: str | None
    org_names: list[str] = field(default_factory=list)

    def date_str(self) -> str:
        """Human-readable date, e.g. 'November 8, 2026'."""
        try:
            return self.event_date.strftime("%B %-d, %Y")
        except ValueError:
            # Windows / older Pythons do not support %-d
            return self.event_date.strftime("%B %d, %Y").replace(" 0", " ")

    def org_line(self) -> str:
        """Space-separated organisation abbreviations/names."""
        return "  •  ".join(n for n in self.org_names if n)


def _load_caption_info(db: Session, request_id: int | None) -> "CaptionInfo | None":
    """Load caption metadata from the DocumentationRequest row."""
    if request_id is None:
        return None
    from app.models.documentation_request import DocumentationRequest

    dr = db.scalar(select(DocumentationRequest).where(DocumentationRequest.id == request_id))
    if dr is None:
        return None
    # Collect org names: ACCESS is always first, then selected logo display names.
    logos = watermark_crud.resolve_logos_for_request(db, request_id)
    org_names = [logo.display_name for logo in logos if logo.display_name]
    # Deduplicate while preserving order (ACCESS is first by resolve contract).
    seen: set[str] = set()
    deduped: list[str] = []
    for n in org_names:
        if n not in seen:
            seen.add(n)
            deduped.append(n)
    # Exclude USTP from the caption org-line — it already appears in the upper-left
    # overlay with the full school name, so showing "USTP" again in the caption
    # strip would be redundant.  ACCESS is never excluded.
    from app.models.watermark_constants import USTP_LOGO_SLUG

    ustp_display_names: set[str] = {
        logo.display_name
        for logo in logos
        if logo.slug == USTP_LOGO_SLUG and logo.display_name
    }
    final_org_names = [
        n for n in deduped
        if n not in ustp_display_names or n == "ACCESS"
    ]

    return CaptionInfo(
        title=dr.title or "",
        event_date=dr.event_date,
        venue=dr.venue or None,
        org_names=final_org_names,
    )


# ── Caption strip renderer ────────────────────────────────────────────────────

def _best_font(size: int) -> Any:
    """Return a Pillow font; falls back to default bitmap if no TTF is found."""
    if ImageFont is None:  # pragma: no cover
        return None
    # Try common system TTF paths (Windows, Linux, macOS).
    candidates = [
        # Windows
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        # Linux (various distros)
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        # macOS
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial Bold.ttf",
        "/Library/Fonts/Arial.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def _text_height(font: Any, draw: Any, text: str, max_width: int) -> tuple[int, str]:
    """Wrap `text` to fit `max_width` and return (total_height_px, wrapped_text)."""
    if not text:
        return 0, ""
    # Estimate average char width for wrapping.
    try:
        bbox = draw.textbbox((0, 0), "A", font=font)
        char_w = max(1, bbox[2] - bbox[0])
    except AttributeError:
        char_w = max(1, font.size // 2 if hasattr(font, "size") else 7)
    chars_per_line = max(10, max_width // char_w)
    wrapped = textwrap.fill(text, width=chars_per_line)
    try:
        bbox = draw.multiline_textbbox((0, 0), wrapped, font=font)
        h = bbox[3] - bbox[1]
    except AttributeError:
        h = wrapped.count("\n") * (char_w * 2) + char_w * 2
    return max(1, h), wrapped


def draw_caption_strip(
    base: Any,
    *,
    caption: "CaptionInfo",
) -> Any:
    """Burn a professional caption strip onto *base* (RGBA Image) in-place.

    The strip is added at the bottom of the image, above the logo strip area.
    Returns the modified base.  Original pixel dimensions are preserved.

    Design:
    - Dark navy background with gold accent bar at top of strip.
    - Line 1 (white, bold): event title.
    - Line 2 (dimmed white): date  •  venue (if available).
    - Line 3 (gold, smaller): organisation names.

    Text scales proportionally to image size; wraps when titles are long.
    Does NOT raise on font load failure (falls back to bitmap default).
    """
    if ImageDraw is None or Image is None:  # pragma: no cover
        return base

    bw, bh = base.size
    strip_h = int(max(_STRIP_MIN_HEIGHT_PX, min(_STRIP_MAX_HEIGHT_PX, bh * _STRIP_HEIGHT_RATIO)))
    h_pad = max(10, int(bw * _H_PADDING_RATIO))
    accent_h = max(3, int(strip_h * _ACCENT_BAR_RATIO * 4))

    # Font sizes proportional to strip height.
    title_size = max(10, int(strip_h * 0.30))
    sub_size = max(8, int(strip_h * 0.22))
    org_size = max(7, int(strip_h * 0.19))

    title_font = _best_font(title_size)
    sub_font = _best_font(sub_size)
    org_font = _best_font(org_size)

    # Create strip canvas.
    strip = Image.new("RGBA", (bw, strip_h), _STRIP_BG)
    draw = ImageDraw.Draw(strip)

    # Gold accent bar across full width.
    draw.rectangle([0, 0, bw, accent_h], fill=_ACCENT_COLOR)

    # Layout text rows with top-padding after the accent bar.
    v_pad = accent_h + max(4, int(strip_h * 0.08))
    max_text_w = bw - h_pad * 2
    y = v_pad

    # Line 1: event title (white, bold font).
    if caption.title:
        _, title_wrapped = _text_height(title_font, draw, caption.title, max_text_w)
        draw.multiline_text(
            (h_pad, y), title_wrapped, font=title_font, fill=_TEXT_WHITE, spacing=2
        )
        try:
            tb = draw.multiline_textbbox((h_pad, y), title_wrapped, font=title_font)
            y = tb[3] + max(2, int(strip_h * 0.05))
        except AttributeError:
            y += title_size + 4

    # Line 2: date  •  venue.
    sub_parts = [caption.date_str()]
    if caption.venue:
        sub_parts.append(caption.venue)
    sub_text = "  •  ".join(sub_parts)
    if sub_text and y < strip_h - sub_size:
        _, sub_wrapped = _text_height(sub_font, draw, sub_text, max_text_w)
        draw.multiline_text(
            (h_pad, y), sub_wrapped, font=sub_font, fill=_TEXT_DIM, spacing=2
        )
        try:
            tb = draw.multiline_textbbox((h_pad, y), sub_wrapped, font=sub_font)
            y = tb[3] + max(2, int(strip_h * 0.04))
        except AttributeError:
            y += sub_size + 3

    # Line 3: organisation names (gold).
    org_text = caption.org_line()
    if org_text and y < strip_h - org_size:
        _, org_wrapped = _text_height(org_font, draw, org_text, max_text_w)
        draw.multiline_text(
            (h_pad, y), org_wrapped, font=org_font, fill=_ACCENT_COLOR, spacing=2
        )

    # Composite strip at the bottom of the image, above the logo band area.
    # We place the caption strip so there is room for logos above it.
    dest_y = max(0, bh - strip_h)
    base.alpha_composite(strip, (0, dest_y))
    return base


def draw_ustp_overlay(base: Any, *, ustp_image: Any = None) -> Any:
    """Render the USTP branding panel in the upper-left corner of *base* (RGBA Image).

    Shows the official USTP logo beside the complete school name on a
    semi-transparent navy backing:

        UNIVERSITY OF SCIENCE AND TECHNOLOGY
        OF SOUTHERN PHILIPPINES

    Args:
        base:        RGBA Image to composite onto.
        ustp_image:  Pre-loaded RGBA Pillow Image of the official USTP logo.
                     Callers should supply this using the ``db`` session they
                     already hold (via ``_load_ustp_image``).  When ``None``
                     the panel renders in text-only mode — useful as a
                     non-breaking fallback but visually degraded.

    Returns the modified base; original dimensions are unchanged.
    """
    if ImageDraw is None or Image is None:  # pragma: no cover
        return base

    bw, bh = base.size
    panel_h = int(max(_USTP_PANEL_MIN_H, min(_USTP_PANEL_MAX_H, bh * _USTP_PANEL_RATIO)))
    h_pad = max(8, int(bw * _H_PADDING_RATIO))
    v_pad = max(4, int(panel_h * 0.10))

    # ── Size the logo to fit inside the panel ────────────────────────────────
    logo_h = max(16, panel_h - v_pad * 2)
    logo_w = logo_h  # start square; adjust for actual aspect below
    if ustp_image is not None:
        iw, ih = ustp_image.size
        scale = logo_h / max(1, ih)
        logo_w = max(16, int(iw * scale))
        ustp_scaled = ustp_image.resize((logo_w, logo_h), Image.Resampling.LANCZOS)
    else:
        ustp_scaled = None
        logo_w = panel_h  # fallback width when no asset

    # ── Measure school-name text ──────────────────────────────────────────────
    name_font_size = max(7, int(panel_h * 0.19))
    name_font = _best_font(name_font_size)
    text_x = h_pad + logo_w + h_pad
    max_text_w = max(60, bw - text_x - h_pad)

    # ── Measure total panel width ─────────────────────────────────────────────
    # Keep panel to left third of image at most so it doesn't cover the subject.
    max_panel_w = max(logo_w + h_pad * 3 + 40, min(bw // 2, int(bw * 0.46)))

    # Build a temporary draw to measure text widths
    _probe = Image.new("RGBA", (1, 1))
    _probe_draw = ImageDraw.Draw(_probe)

    def _text_w(text: str, font: Any) -> int:
        try:
            bbox = _probe_draw.textbbox((0, 0), text, font=font)
            return max(1, bbox[2] - bbox[0])
        except AttributeError:
            return max(1, len(text) * max(1, name_font_size // 2))

    name1_w = _text_w(USTP_LINE1, name_font)
    name2_w = _text_w(USTP_LINE2, name_font)
    panel_w = min(max_panel_w, text_x + max(name1_w, name2_w) + h_pad)

    # ── Draw the backing rectangle ────────────────────────────────────────────
    panel = Image.new("RGBA", (panel_w, panel_h), _USTP_BACKING)
    draw = ImageDraw.Draw(panel)

    # ── Composite USTP logo ───────────────────────────────────────────────────
    if ustp_scaled is not None:
        logo_y = max(0, (panel_h - logo_h) // 2)
        panel.alpha_composite(ustp_scaled, (h_pad, logo_y))

    # ── Draw school name lines ────────────────────────────────────────────────
    line_gap = max(2, int(panel_h * 0.04))
    total_text_h = name_font_size * 2 + line_gap
    text_y = max(v_pad, (panel_h - total_text_h) // 2)

    draw.text((text_x, text_y), USTP_LINE1, font=name_font, fill=_TEXT_WHITE)
    draw.text((text_x, text_y + name_font_size + line_gap), USTP_LINE2, font=name_font, fill=_TEXT_WHITE)

    # ── Composite onto the base image ─────────────────────────────────────────
    base.alpha_composite(panel, (0, 0))
    return base


def _media_lock(media_id: int) -> threading.Lock:
    with _locks_guard:
        lock = _media_locks.get(media_id)
        if lock is None:
            lock = threading.Lock()
            _media_locks[media_id] = lock
        return lock


def _resolve_local_path(file_url: str) -> Path | None:
    raw = (file_url or "").strip()
    if raw.startswith("/uploads/"):
        return Path(settings.upload_dir) / raw.removeprefix("/uploads/")
    if raw.startswith("uploads/"):
        return Path(settings.upload_dir) / raw.removeprefix("uploads/")
    return None


def load_image_bytes(file_url: str) -> bytes | None:
    """Load image bytes from local uploads or Supabase/storage URL."""
    local = _resolve_local_path(file_url)
    if local is not None and local.is_file():
        return local.read_bytes()
    from app.services.media_file_bytes import read_media_file_bytes

    try:
        return read_media_file_bytes(file_url, timeout=120.0)
    except Exception:
        logger.exception("Failed reading media bytes for watermark")
        return None


def derivative_blob_available(file_url: str | None) -> bool:
    raw = (file_url or "").strip()
    if not raw:
        return False
    local = _resolve_local_path(raw)
    if local is not None:
        return local.is_file()
    if raw.startswith("supabase-ref:") or raw.startswith("http://") or raw.startswith("https://"):
        # Existence probe: attempt a short read; treat failure as missing.
        data = load_image_bytes(raw)
        return bool(data)
    return False


def _open_rgba(content: bytes) -> Any:
    assert Image is not None and ImageOps is not None
    im = Image.open(BytesIO(content))
    im = ImageOps.exif_transpose(im)
    return im.convert("RGBA")


def circular_logo_badge(
    logo: Any,
    *,
    diameter: int,
    opacity: float,
    show_border: bool,
    circle_background: bool,
) -> Any:
    """Fit logo inside a perfect circular frame using contain scaling (no crop/stretch)."""
    assert Image is not None and ImageDraw is not None
    diameter = max(32, int(diameter))
    canvas = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))

    if circle_background:
        bg = Image.new("RGBA", (diameter, diameter), (255, 255, 255, 230))
        mask = Image.new("L", (diameter, diameter), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, diameter - 1, diameter - 1), fill=255)
        canvas = Image.composite(bg, canvas, mask)

    pad = max(4, diameter // 10)
    inner = max(8, diameter - pad * 2)
    lw, lh = logo.size
    scale = min(inner / max(lw, 1), inner / max(lh, 1))
    nw = max(1, int(round(lw * scale)))
    nh = max(1, int(round(lh * scale)))
    resized = logo.resize((nw, nh), Image.Resampling.LANCZOS)
    ox = (diameter - nw) // 2
    oy = (diameter - nh) // 2
    canvas.alpha_composite(resized, (ox, oy))

    clip = Image.new("L", (diameter, diameter), 0)
    ImageDraw.Draw(clip).ellipse((0, 0, diameter - 1, diameter - 1), fill=255)
    canvas.putalpha(clip)

    if show_border:
        border = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
        draw = ImageDraw.Draw(border)
        draw.ellipse(
            (1, 1, diameter - 2, diameter - 2),
            outline=(0, 82, 212, 180),
            width=max(2, diameter // 48),
        )
        canvas = Image.alpha_composite(canvas, border)

    if opacity < 0.999:
        r, g, b, a = canvas.split()
        a = a.point(lambda p: int(p * max(0.0, min(1.0, opacity))))
        canvas = Image.merge("RGBA", (r, g, b, a))
    return canvas


def _load_ustp_image(db: Session) -> Any | None:
    """Load the official USTP logo using the existing DB session.

    Returns an RGBA Pillow Image, or None if the logo cannot be found or loaded.
    Logs warnings at each failure point so degraded rendering is never silent.
    """
    from app.models.watermark_constants import USTP_LOGO_SLUG

    ustp_logo = watermark_crud.get_logo_by_slug(db, USTP_LOGO_SLUG)
    if ustp_logo is None:
        logger.warning(
            "USTP logo DB record not found (slug=%r). "
            "Run ensure_builtin_logos() to seed it. "
            "Overlay will render in text-only mode.",
            USTP_LOGO_SLUG,
        )
        return None

    raw = load_image_bytes(ustp_logo.file_url)
    if not raw:
        logger.warning(
            "USTP logo file could not be loaded for logo id=%s. "
            "Overlay will render in text-only mode.",
            ustp_logo.id,
        )
        return None

    try:
        return _open_rgba(raw)
    except Exception:
        logger.exception(
            "Failed to open USTP logo image for logo id=%s. "
            "Overlay will render in text-only mode.",
            ustp_logo.id,
        )
        return None


def compose_watermarked_photo(
    photo_bytes: bytes,
    logo_images: list[Any],
    *,
    placement: str,
    diameter: int,
    spacing: int,
    margin: int,
    opacity: float,
    show_border: bool,
    circle_background: bool,
    caption: "CaptionInfo | None" = None,
    ustp_image: Any = None,
    ustp_overlay: bool = True,
) -> bytes:
    """Compose the watermarked derivative.

    Parameters (original, unchanged behaviour when ``caption`` is not provided):
        photo_bytes       – raw JPEG/PNG/WEBP source
        logo_images       – list of RGBA Pillow Images, ACCESS first
        placement         – "bottom_right" / "bottom_left" / "bottom_center"
        diameter          – badge circle px
        spacing           – gap between badges px
        margin            – edge margin px
        opacity           – badge opacity 0–1
        show_border       – draw circle border
        circle_background – white circle behind logo
        caption           – optional CaptionInfo; when given, renders a navy/gold
                            caption strip below the logo badges.  Backward-
                            compatible: existing callers that omit this kwarg get
                            the original output unchanged.
        ustp_image        – pre-loaded RGBA Pillow Image of the USTP logo.  Pass
                            the result of ``_load_ustp_image(db)`` from the pipeline.
                            When None the overlay renders in text-only mode.
        ustp_overlay      – False skips the USTP panel. With caption=None this is the
                            original legacy watermark (logo badges only).

    Returns JPEG bytes.  Output dimensions always equal the input image.
    """
    assert Image is not None
    base = _open_rgba(photo_bytes)

    # ── Caption strip (rendered first so logos composite on top) ─────────────
    if caption is not None:
        base = draw_caption_strip(base, caption=caption)

    # ── USTP upper-left branding panel ────────────────────────────────────────
    if ustp_overlay:
        base = draw_ustp_overlay(base, ustp_image=ustp_image)

    # ── Circular logo badges ──────────────────────────────────────────────────
    badges = [
        circular_logo_badge(
            logo,
            diameter=diameter,
            opacity=opacity,
            show_border=show_border,
            circle_background=circle_background,
        )
        for logo in logo_images
    ]
    if not badges:
        out = BytesIO()
        base.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
        return out.getvalue()

    total_w = sum(b.size[0] for b in badges) + spacing * (len(badges) - 1)
    row_h = max(b.size[1] for b in badges)
    strip = Image.new("RGBA", (total_w, row_h), (0, 0, 0, 0))
    x = 0
    for badge in badges:
        strip.alpha_composite(badge, (x, (row_h - badge.size[1]) // 2))
        x += badge.size[0] + spacing

    bw, bh = base.size
    max_strip_w = max(32, bw - margin * 2)
    if strip.size[0] > max_strip_w:
        scale = max_strip_w / strip.size[0]
        strip = strip.resize(
            (max(1, int(strip.size[0] * scale)), max(1, int(strip.size[1] * scale))),
            Image.Resampling.LANCZOS,
        )

    sw, sh = strip.size
    y = max(0, bh - margin - sh)
    place = (placement or PLACEMENT_BOTTOM_RIGHT).strip().lower()
    if place == PLACEMENT_BOTTOM_LEFT:
        x0 = margin
    elif place == PLACEMENT_BOTTOM_CENTER:
        x0 = max(0, (bw - sw) // 2)
    else:
        x0 = max(0, bw - margin - sw)

    base.alpha_composite(strip, (x0, y))
    out = BytesIO()
    base.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue()


# ── Fixed-template compositor (V14) ──────────────────────────────────────────
# Template path: app/watermark_assets/fixed_template.png
# This is the official approved template (v10_clean) with:
#   - Transparent photo window (checkerboard removed)
#   - Navy footer with ACCESS/USTP branding baked in
#   - Building silhouette and gold/blue wave artwork preserved on the right
# Dynamic org logos composite directly over the badge zone at runtime.

_TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "watermark_assets" / "fixed_template.png"

# V15: footer-only template with no header overlay (USTP strip, official ACCESS
# seal and wordmark at left, clear centre for captions, building artwork at right
# for org badges). Built by scripts/build_watermark_template_v15.py; same size as V14.
_TEMPLATE_V15_PATH = (
    Path(__file__).resolve().parent.parent / "watermark_assets" / "fixed_template_v15.png"
)

TEMPLATE_VERSION_LEGACY = "legacy"
TEMPLATE_VERSION_V14 = "v14"
TEMPLATE_VERSION_V15 = "v15"


@dataclass(frozen=True)
class _FooterLayout:
    footer_top: int
    cap_x1: int
    cap_x2: int
    badge_diam: int
    badge_space: int
    badge_pad: int
    badge_y_ctr: int
    badge_x1_min: int
    # Shrink caption fonts until title, date/venue and tagline all fit (else lines drop).
    fit_all_lines: bool = False


# Pixel geometry in template coordinates (1672x941).
_FOOTER_LAYOUTS: dict[str, _FooterLayout] = {
    TEMPLATE_VERSION_V14: _FooterLayout(
        footer_top=760, cap_x1=415, cap_x2=1130,
        badge_diam=110, badge_space=14, badge_pad=12, badge_y_ctr=854, badge_x1_min=1200,
    ),
    # V15: USTP strip y≈686..768, main row below it. Caption zone sits between the
    # ACCESS wordmark divider (x≈456) and the gold swoosh; badges over the building.
    TEMPLATE_VERSION_V15: _FooterLayout(
        footer_top=772, cap_x1=476, cap_x2=1126,
        badge_diam=110, badge_space=14, badge_pad=12, badge_y_ctr=858, badge_x1_min=1200,
        fit_all_lines=True,
    ),
}


def active_template_version() -> str:
    """Configured watermark mode (WATERMARK_TEMPLATE_VERSION): legacy, v14 or v15.

    Unknown or empty values resolve to legacy so a misconfiguration never applies
    a template the Admin did not choose.
    """
    raw = (getattr(settings, "watermark_template_version", "") or "").strip().lower()
    return raw if raw in _FOOTER_LAYOUTS else TEMPLATE_VERSION_LEGACY


def _normalize_template_version(version: str | None) -> str:
    """Fixed-template version for compose_fixed_template_watermark (never legacy)."""
    raw = (version or "").strip().lower()
    if raw in _FOOTER_LAYOUTS:
        return raw
    active = active_template_version()
    return active if active in _FOOTER_LAYOUTS else TEMPLATE_VERSION_V14


def _template_path(version: str) -> Path:
    return _TEMPLATE_V15_PATH if version == TEMPLATE_VERSION_V15 else _TEMPLATE_PATH


# Cache the loaded templates and their window bounds (keyed by path) so the first
# call pays the scan cost and subsequent calls reuse the result.
_tpl_cache: dict = {}


def _load_fixed_template(
    path: Path | None = None,
) -> tuple["Any", int, int, int, int, int, int] | None:
    """Load a fixed template and return (image, W, H, WIN_LEFT, WIN_TOP, WIN_RIGHT, WIN_BOT).

    Returns None if the template file is missing or cannot be opened.
    Caches result for the lifetime of the process.
    """
    path = path or _TEMPLATE_PATH
    if not path.is_file():
        return None
    mtime = path.stat().st_mtime
    cache_key = str(path)
    cached = _tpl_cache.get(cache_key)
    if cached and cached[0] == mtime:
        return cached[1]

    try:
        tpl = Image.open(path).convert("RGBA")
    except Exception:
        logger.exception("Failed to open fixed watermark template")
        return None

    W, H = tpl.size
    # Measure transparent window bounds by scanning for alpha=0 pixels.
    t_top = t_bot = t_left = t_right = None
    for y in range(H):
        for x in range(W):
            if tpl.getpixel((x, y))[3] == 0:
                if t_top is None or y < t_top:    t_top  = y
                if t_bot is None or y > t_bot:    t_bot  = y
                if t_left is None or x < t_left:  t_left  = x
                if t_right is None or x > t_right: t_right = x

    result = (tpl, W, H,
              t_left or 0, t_top or 0,
              t_right or W - 1, t_bot or int(H * 0.80))
    _tpl_cache[cache_key] = (mtime, result)
    return result


def compose_fixed_template_watermark(
    photo_bytes: bytes,
    org_logo_images: list["Any"],
    *,
    caption: "CaptionInfo | None" = None,
    template_version: str | None = None,
) -> bytes:
    """Compose a watermarked photo using the approved fixed template (V14 or V15).

    Layout:
      1. Photo layer: photo fitted into the transparent window (COVER for
         landscape, blurred-background CONTAIN for portrait).
      2. Template layer: composited on top -- frame, USTP/ACCESS branding,
         waves, navy footer are all baked in.
      3. Caption: title, date/venue, tagline rendered in the footer caption
         zone (x=415..1130), centred, no background rectangle.
      4. Dynamic org logos: caller-supplied list of RGBA PIL Images, rendered
         as circular badges right-aligned in the badge zone.  No logos are
         hardcoded; the list comes from Admin WatermarkLogo records.

    Falls back to the legacy compose_watermarked_photo() path if the template
    file is missing.  Caller must catch exceptions.

    Args:
        photo_bytes:     Raw JPEG/PNG/WEBP source bytes.
        org_logo_images: List of RGBA PIL Images from Admin WatermarkLogo
                         records (resolved by watermark_crud.resolve_logos_for_request).
                         May be empty; badge zone will show nothing.
        caption:         Optional CaptionInfo for the footer text.
        template_version: "v14" or "v15"; defaults to WATERMARK_TEMPLATE_VERSION.

    Returns JPEG bytes at the same resolution as the template (1672x941).
    """
    assert Image is not None

    version = _normalize_template_version(template_version)
    layout = _FOOTER_LAYOUTS[version]
    tpl_path = _template_path(version)
    tpl_data = _load_fixed_template(tpl_path)
    if tpl_data is None:
        raise RuntimeError("Fixed watermark template not found: " + str(tpl_path))

    clean_tpl, W, H, WIN_LEFT, WIN_TOP, WIN_RIGHT, WIN_BOT = tpl_data
    WIN_W = WIN_RIGHT - WIN_LEFT
    WIN_H = WIN_BOT   - WIN_TOP

    # ── 1. Fit photo into window ───────────────────────────────────────────────
    from PIL import ImageEnhance, ImageFilter, ImageOps as _IO

    photo = Image.open(BytesIO(photo_bytes))
    photo = _IO.exif_transpose(photo).convert("RGBA")
    pw, ph = photo.size
    is_landscape = pw > ph * 1.05

    if is_landscape:
        scale = max(WIN_W / pw, WIN_H / ph)
        nw = max(1, int(pw * scale))
        nh = max(1, int(ph * scale))
        scaled  = photo.resize((nw, nh), Image.Resampling.LANCZOS)
        ox = (nw - WIN_W) // 2
        oy = (nh - WIN_H) // 2
        cropped = scaled.crop((ox, oy, ox + WIN_W, oy + WIN_H))
    else:
        # Portrait/square: blurred background + contained photo
        bg_scale = max(WIN_W / pw, WIN_H / ph)
        bgw = max(1, int(pw * bg_scale))
        bgh = max(1, int(ph * bg_scale))
        bg  = photo.resize((bgw, bgh), Image.Resampling.LANCZOS)
        bx  = max(0, (bgw - WIN_W) // 2)
        by  = max(0, (bgh - WIN_H) // 2)
        bg_crop = bg.crop((bx, by, bx + WIN_W, by + WIN_H))
        if bg_crop.size != (WIN_W, WIN_H):
            pad = Image.new("RGBA", (WIN_W, WIN_H), (10, 20, 50, 255))
            pad.alpha_composite(bg_crop)
            bg_crop = pad
        blurred = bg_crop.filter(ImageFilter.GaussianBlur(radius=20))
        blurred = ImageEnhance.Brightness(blurred).enhance(0.48)
        scale2 = min(WIN_W / pw, WIN_H / ph) * 0.96
        nw2    = max(1, int(pw * scale2))
        nh2    = max(1, int(ph * scale2))
        scaled2 = photo.resize((nw2, nh2), Image.Resampling.LANCZOS)
        ox2 = (WIN_W - nw2) // 2
        oy2 = (WIN_H - nh2) // 2
        canvas = blurred.convert("RGBA")
        canvas.alpha_composite(scaled2, (ox2, oy2))
        cropped = canvas

    # Place photo into full-size canvas at the window position
    photo_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    photo_layer.alpha_composite(cropped, (WIN_LEFT, WIN_TOP))

    # ── 2. Composite template over photo ──────────────────────────────────────
    result = photo_layer.copy()
    result.alpha_composite(clean_tpl)

    # ── 3. Render captions ────────────────────────────────────────────────────
    if caption is not None:
        result = _render_fixed_template_captions(result, caption, W=W, H=H, layout=layout)

    # ── 4. Render dynamic org-logo badges ─────────────────────────────────────
    result = _render_fixed_template_badges(
        result, org_logo_images, W=W, H=H, layout=layout
    )

    # ── 5. Output JPEG ────────────────────────────────────────────────────────
    out = BytesIO()
    result.convert("RGB").save(out, format="JPEG", quality=93, optimize=True)
    return out.getvalue()


def _render_fixed_template_captions(
    result: "Any",
    caption: "CaptionInfo",
    *,
    W: int,
    H: int,
    layout: "_FooterLayout | None" = None,
) -> "Any":
    """Render event captions in the footer caption zone (no background rectangle)."""
    assert ImageDraw is not None

    layout = layout or _FOOTER_LAYOUTS[TEMPLATE_VERSION_V14]
    FOOTER_TOP = layout.footer_top
    CAP_X1 = layout.cap_x1;  CAP_X2 = layout.cap_x2
    CAP_Y1 = FOOTER_TOP + 15;  CAP_Y2 = H - 12
    CAP_H  = CAP_Y2 - CAP_Y1
    SAFE_W = CAP_X2 - CAP_X1

    draw = ImageDraw.Draw(result)
    sf   = W / 1672

    C_WHITE = (255, 255, 255, 255)
    C_DIM   = (190, 210, 240, 230)
    C_GOLD  = (240, 185,  50, 255)

    def _fit(text: str, sz_start: int, sz_min: int, multiline: bool):
        sz = sz_start
        while sz >= sz_min:
            font = _best_font(sz)
            if multiline:
                try:
                    bb  = draw.textbbox((0, 0), "A", font=font)
                    cw  = max(1, bb[2] - bb[0])
                except Exception:
                    cw = max(1, sz // 2)
                wrapped = textwrap.fill(text, width=max(8, SAFE_W // cw))
            else:
                wrapped = text
            try:
                tb = draw.multiline_textbbox((0, 0), wrapped, font=font)
                tw = tb[2] - tb[0];  th = tb[3] - tb[1]
            except Exception:
                tw, th = SAFE_W + 1, sz
            if tw <= SAFE_W:
                return font, wrapped, max(1, th)
            sz -= 2
        return _best_font(sz_min), text, sz_min

    sub = "  |  ".join(p for p in [caption.date_str(), caption.venue or ""] if p)
    tagline = _get_tagline()
    LINE_GAP = max(4, int(CAP_H * 0.055))

    def _build_lines(scale: float) -> list:
        s = sf * scale
        TITLE_START = max(16, int(36 * s));  TITLE_MIN = max(13, int(24 * s))
        SUB_SZ      = max(12, int(20 * s));  SUB_MIN   = max(10, int(14 * s))
        TAG_SZ      = max( 9, int(14 * s))
        out = []
        if caption.title:
            f, w, h = _fit(caption.title, TITLE_START, TITLE_MIN, True)
            out.append((f, w, h, C_WHITE, max(2, int(TITLE_START * 0.14))))
        if sub:
            f, w, h = _fit(sub, SUB_SZ, SUB_MIN, True)
            out.append((f, w, h, C_DIM, 2))
        if tagline:
            f, w, h = _fit(tagline, TAG_SZ, max(8, TAG_SZ - 3), False)
            out.append((f, w, h, C_GOLD, 2))
        return out

    def _block_h(ls: list) -> int:
        return sum(ln[2] for ln in ls) + LINE_GAP * (len(ls) - 1) + 6

    lines = _build_lines(1.0)
    if layout.fit_all_lines:
        for scale in (0.92, 0.85, 0.78, 0.72, 0.66):
            if _block_h(lines) <= CAP_H:
                break
            lines = _build_lines(scale)
    if not lines:
        return result

    total_h  = min(sum(ln[2] for ln in lines) + LINE_GAP * (len(lines) - 1), CAP_H)
    y        = CAP_Y1 + max(6, (CAP_H - total_h) // 2)

    for font, wrapped, bh, colour, spacing in lines:
        if y + bh > CAP_Y2:
            break
        try:
            tb = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=spacing)
            lw = min(tb[2] - tb[0], SAFE_W)
        except Exception:
            lw = SAFE_W
        x = CAP_X1 + (SAFE_W - lw) // 2
        draw.multiline_text((x, y), wrapped, font=font, fill=colour,
                            spacing=spacing, align="center")
        y += bh + LINE_GAP
    return result


def _get_tagline() -> str:
    """Return the ACCESS tagline from system branding, with safe fallback."""
    try:
        from app.models.system_branding import DEFAULT_TAGLINE
        return DEFAULT_TAGLINE or ""
    except Exception:
        return "Capture. Deliver. Elevate"


def _render_fixed_template_badges(
    result: "Any",
    org_logos: list["Any"],
    *,
    W: int,
    H: int,
    layout: "_FooterLayout | None" = None,
) -> "Any":
    """Render dynamic org-logo badges right-aligned in the badge zone.

    The official template (v10_clean) preserves the original building
    silhouette and gold/blue wave artwork on the right. Dynamic badges from
    Admin WatermarkLogo records composite directly over the baked placeholder
    circle positions, replacing them. No navy cover is applied -- the original
    template artwork shows through wherever a badge is not placed.
    No logo is hardcoded.
    """
    if not org_logos:
        return result

    layout = layout or _FOOTER_LAYOUTS[TEMPLATE_VERSION_V14]
    FOOTER_TOP   = layout.footer_top
    BADGE_DIAM   = layout.badge_diam
    BADGE_SPACE  = layout.badge_space
    BADGE_PAD    = layout.badge_pad
    BADGE_Y_CTR  = layout.badge_y_ctr
    BADGE_X2     = W - BADGE_PAD
    BADGE_X1_MIN = layout.badge_x1_min

    badges = [
        circular_logo_badge(
            logo,
            diameter=BADGE_DIAM,
            opacity=1.0,
            show_border=True,
            circle_background=True,
        )
        for logo in org_logos
    ]

    # Scale down if too many logos to fit
    max_w   = BADGE_X2 - BADGE_X1_MIN - BADGE_PAD * 2
    total_w = sum(b.size[0] for b in badges) + BADGE_SPACE * (len(badges) - 1)
    if total_w > max_w:
        shrink = max_w / max(1, total_w)
        badges = [
            b.resize(
                (max(1, int(b.size[0] * shrink)), max(1, int(b.size[1] * shrink))),
                Image.Resampling.LANCZOS,
            )
            for b in badges
        ]
        total_w = sum(b.size[0] for b in badges) + BADGE_SPACE * (len(badges) - 1)

    # Right-align within the badge zone
    bx = BADGE_X2 - total_w - BADGE_PAD
    for badge in badges:
        bw, bh = badge.size
        by = BADGE_Y_CTR - bh // 2
        result.alpha_composite(badge, (max(0, bx), max(FOOTER_TOP, by)))
        bx += bw + BADGE_SPACE
    return result
def store_watermarked_bytes(content: bytes, *, media_id: int) -> str | None:
    """Store derivative under watermarked/ folder.

    Production requires Supabase (local ``uploads/watermarked`` is not publicly
    mounted). Dev/test may fall back to local disk, still served via JWT stream.
    Local/dev never uploads to Supabase unless env isolation allows mutations.
    """
    file_name = f"{media_id}.jpg"
    from app.env_isolation import supabase_mutations_allowed
    from app.services.supabase_storage import is_supabase_storage_configured, upload_media_bytes

    if is_supabase_storage_configured() and supabase_mutations_allowed(settings_obj=settings):
        url = upload_media_bytes(
            content,
            file_name=file_name,
            folder="watermarked",
            user_id=None,
        )
        if url:
            return url
        logger.error("Supabase watermark upload failed for media_id=%s", media_id)
        if settings.is_production:
            return None

    if settings.is_production:
        logger.error(
            "Refusing local watermarked storage in production for media_id=%s "
            "(uploads/watermarked is not a public production mount).",
            media_id,
        )
        return None

    dest_dir = Path(settings.upload_dir) / "watermarked"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / file_name
    if dest.exists():
        # Overwrite in place for stable media_id path (avoids orphans on retry).
        pass
    dest.write_bytes(content)
    return f"/uploads/watermarked/{dest.name}"


def should_watermark_media(media: MediaFile) -> bool:
    if media.media_category != MEDIA_CATEGORY_EVENT:
        return False
    ft = (media.file_type or "").strip().lower()
    if ft not in ("photo", "image", "jpg", "jpeg", "png", "webp"):
        return False
    if media.request_id is None:
        return False
    return True


def _snapshot_dict(
    db: Session, *, request_id: int | None, logos: list, template_version: str
) -> dict:
    raw = watermark_crud.build_config_snapshot(
        db, request_id=request_id, logos=logos, template_version=template_version
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _configs_equivalent(existing: str | None, desired: dict) -> bool:
    """Whether a ready derivative may be kept on a non-forced run.

    Only logos and Admin settings are compared, for every mode. Caption, USTP
    branding and template mode changes never replace a ready derivative; only the
    explicit Admin retry (force=True) regenerates it.
    """
    try:
        cur = json.loads(existing or "{}")
    except json.JSONDecodeError:
        return False
    return cur.get("logos") == desired.get("logos") and cur.get("settings") == desired.get(
        "settings"
    )


def _snapshot_template_version(snapshot: dict) -> str:
    """Mode a snapshot was rendered with; snapshots without one are legacy."""
    raw = str(snapshot.get("template_version") or "").strip().lower()
    return raw if raw in _FOOTER_LAYOUTS else TEMPLATE_VERSION_LEGACY


def _caption_outdated(existing: str | None, current_caption: dict) -> bool:
    """True when a V14/V15 derivative shows event details that have since changed.

    Informational only (never triggers regeneration). Legacy derivatives draw no
    caption, so they are never caption-outdated.
    """
    try:
        cur = json.loads(existing or "{}")
    except json.JSONDecodeError:
        return False
    if not isinstance(cur, dict) or _snapshot_template_version(cur) == TEMPLATE_VERSION_LEGACY:
        return False
    recorded = cur.get("caption")
    if not isinstance(recorded, dict):
        return False
    recorded = {k: v for k, v in recorded.items() if k != "applied"}
    return recorded != current_caption


def _rendering_template_version(media_id: int) -> str:
    """Mode that will actually render: v14/v15 when its template file exists, else legacy."""
    template_version = active_template_version()
    if template_version in _FOOTER_LAYOUTS:
        if _template_path(template_version).is_file():
            return template_version
        logger.warning(
            "Watermark template %s not found at %s; using legacy watermark for media_id=%s",
            template_version,
            _template_path(template_version),
            media_id,
        )
    return TEMPLATE_VERSION_LEGACY


def _merge_snapshot(base: dict, **extra: Any) -> str:
    out = dict(base)
    out.update(extra)
    return json.dumps(out, separators=(",", ":"))


def process_media_watermark(
    db: Session,
    media_id: int,
    *,
    force: bool = False,
) -> MediaFile | None:
    """Process watermark for one media row.

    ``force=True`` is for explicit Admin retry (regenerates even when ready).
    Concurrent calls for the same media_id are serialized; a second attempt
    that cannot acquire the lock returns the current row without starting work.
    """
    lock = _media_lock(media_id)
    acquired = lock.acquire(blocking=False)
    if not acquired:
        logger.info("Watermark already in progress for media_id=%s; skipping", media_id)
        return media_crud.get(db, media_id)

    try:
        return _process_media_watermark_locked(db, media_id, force=force)
    finally:
        lock.release()


def _process_media_watermark_locked(
    db: Session, media_id: int, *, force: bool
) -> MediaFile | None:
    media = media_crud.get(db, media_id)
    if media is None:
        return None

    # Never mutate the original file_url column.
    original_url = media.file_url

    if not should_watermark_media(media):
        media.watermark_status = WATERMARK_SKIPPED
        media.watermarked_file_url = None
        db.commit()
        db.refresh(media)
        return media

    settings_row = watermark_crud.settings_payload(db)
    if not settings_row.get("enabled", True):
        media.watermark_status = WATERMARK_SKIPPED
        media.watermark_config_snapshot = json.dumps({"reason": "disabled"})
        db.commit()
        db.refresh(media)
        return media

    if Image is None:
        media.watermark_status = WATERMARK_FAILED
        media.watermark_config_snapshot = json.dumps({"error": "Pillow unavailable"})
        db.commit()
        db.refresh(media)
        return media

    logos = watermark_crud.resolve_logos_for_request(db, media.request_id)
    # Mode comes from WATERMARK_TEMPLATE_VERSION (default legacy).
    template_version = _rendering_template_version(media_id)
    desired = _snapshot_dict(
        db, request_id=media.request_id, logos=logos, template_version=template_version
    )

    if (
        not force
        and (media.watermark_status or "").strip().lower() == WATERMARK_READY
        and (media.watermarked_file_url or "").strip()
        and _configs_equivalent(media.watermark_config_snapshot, desired)
        and derivative_blob_available(media.watermarked_file_url)
    ):
        if _caption_outdated(
            media.watermark_config_snapshot,
            watermark_crud.caption_snapshot_metadata(db, media.request_id),
        ):
            logger.info(
                "Watermark caption for media_id=%s predates event detail changes; "
                "kept until an Admin retries",
                media_id,
            )
        logger.info("Watermark already ready for media_id=%s; skip regenerate", media_id)
        return media

    media.watermark_status = WATERMARK_PENDING
    media.watermark_config_snapshot = _merge_snapshot(
        desired, pending_since=datetime.now(timezone.utc).isoformat()
    )
    db.commit()

    photo_bytes = load_image_bytes(original_url)
    if not photo_bytes:
        media.watermark_status = WATERMARK_FAILED
        media.watermark_config_snapshot = _merge_snapshot(
            desired, error="Could not load original photo"
        )
        db.commit()
        db.refresh(media)
        return media

    logo_images = []
    for logo in logos:
        raw = load_image_bytes(logo.file_url)
        if not raw:
            logger.warning("Skipping missing watermark logo id=%s", logo.id)
            continue
        try:
            logo_images.append(_open_rgba(raw))
        except Exception:
            logger.exception("Failed opening logo id=%s", logo.id)

    if not logo_images:
        media.watermark_status = WATERMARK_FAILED
        media.watermark_config_snapshot = _merge_snapshot(
            desired, error="No logos could be loaded"
        )
        db.commit()
        db.refresh(media)
        return media

    try:
        # v14/v15: fixed template with captions and dynamic WatermarkLogo badges.
        # legacy (or a missing template file): original logo-badge overlay only,
        # no caption strip and no USTP panel.
        if template_version in _FOOTER_LAYOUTS:
            wm_bytes = compose_fixed_template_watermark(
                photo_bytes,
                logo_images,       # dynamic org logos from DB
                caption=_load_caption_info(db, media.request_id),
                template_version=template_version,
            )
        else:
            wm_bytes = compose_watermarked_photo(
                photo_bytes,
                logo_images,
                placement=str(settings_row.get("placement") or PLACEMENT_BOTTOM_RIGHT),
                diameter=int(settings_row.get("logo_diameter_px") or 96),
                spacing=int(settings_row.get("spacing_px") or 12),
                margin=int(settings_row.get("margin_px") or 24),
                opacity=float(settings_row.get("opacity") or 0.92),
                show_border=bool(settings_row.get("show_circle_border", True)),
                circle_background=bool(settings_row.get("circle_background", True)),
                ustp_overlay=False,
            )
        stored = store_watermarked_bytes(wm_bytes, media_id=media.id)
        if not stored:
            raise RuntimeError("Failed to store watermarked derivative")
        old = media.watermarked_file_url
        media.watermarked_file_url = stored
        media.watermark_status = WATERMARK_READY
        media.watermark_config_snapshot = _merge_snapshot(
            desired, template_version=template_version
        )
        # Original must remain untouched.
        media.file_url = original_url
        db.commit()
        db.refresh(media)
        if old and old.strip() and old != stored:
            try:
                media_crud.discard_stored_upload_blob(old)
            except Exception:
                logger.exception(
                    "Failed deleting prior watermarked blob for media %s", media_id
                )
        return media
    except Exception as exc:
        logger.exception("Watermark processing failed for media_id=%s", media_id)
        media.file_url = original_url
        media.watermark_status = WATERMARK_FAILED
        media.watermark_config_snapshot = _merge_snapshot(desired, error=str(exc)[:500])
        db.commit()
        db.refresh(media)
        return media


def schedule_media_watermark(media_id: int, *, force: bool = False) -> None:
    """Queue watermark job on the shared media worker pool."""

    def _run() -> None:
        db = SessionLocal()
        try:
            process_media_watermark(db, media_id, force=force)
        except Exception:
            logger.exception("Background watermark failed media_id=%s", media_id)
        finally:
            db.close()

    try:
        from app.services.deferred_media_pipeline import get_media_evaluation_executor

        get_media_evaluation_executor().submit(_run)
    except Exception:
        _run()


def display_media_file_url(media: MediaFile) -> str:
    """Preferred display URL: watermarked when ready, else original (DB file_url)."""
    wm_status = (getattr(media, "watermark_status", None) or "").strip().lower()
    wm_url = (getattr(media, "watermarked_file_url", None) or "").strip()
    if wm_status == WATERMARK_READY and wm_url:
        return wm_url
    return (getattr(media, "file_url", None) or "").strip()


def original_media_file_url(media: MediaFile) -> str:
    """Always the database original."""
    return (getattr(media, "file_url", None) or "").strip()


def resolve_stream_source_url(media: MediaFile, *, variant: str = "display") -> str:
    """Pick blob URL for JWT stream endpoints.

    * ``display`` (default): watermarked when ready for event photos; videos always original.
    * ``original``: always DB ``file_url``.
    """
    v = (variant or "display").strip().lower()
    if v == "original":
        return original_media_file_url(media)
    ft = (getattr(media, "file_type", None) or "").strip().lower()
    if ft in ("video", "mp4", "mov", "webm", "mkv", "m4v", "3gp", "avi"):
        return original_media_file_url(media)
    return display_media_file_url(media)


def mark_pending_for_event_photo(db: Session, media: MediaFile) -> MediaFile:
    if not should_watermark_media(media):
        media.watermark_status = WATERMARK_SKIPPED
        db.commit()
        db.refresh(media)
        return media
    settings_row = watermark_crud.settings_payload(db)
    if not settings_row.get("enabled", True):
        media.watermark_status = WATERMARK_SKIPPED
        db.commit()
        db.refresh(media)
        return media
    media.watermark_status = WATERMARK_PENDING
    media.watermark_config_snapshot = json.dumps(
        {"pending_since": datetime.now(timezone.utc).isoformat()},
        separators=(",", ":"),
    )
    db.commit()
    db.refresh(media)
    return media


def _recovery_attempts(snapshot: str | None) -> int:
    try:
        data = json.loads(snapshot or "{}")
    except json.JSONDecodeError:
        return 0
    try:
        return int(data.get("recovery_attempts") or 0)
    except (TypeError, ValueError):
        return 0


def recover_stale_pending_watermarks(
    db: Session,
    *,
    older_than_seconds: int = STALE_PENDING_SECONDS,
    limit: int = 25,
) -> dict[str, int]:
    """Recover watermark rows stuck in ``pending`` after process interruption.

    Policy:
    * Pending longer than ``older_than_seconds`` (by ``uploaded_at`` or
      ``pending_since``) are re-queued.
    * After ``MAX_RECOVERY_ATTEMPTS`` failed recoveries, mark ``failed``.
    * Never deletes or overwrites the original ``file_url``.
    * Uses the same per-media lock as normal processing.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max(30, older_than_seconds))
    rows = list(
        db.scalars(
            select(MediaFile)
            .where(MediaFile.watermark_status == WATERMARK_PENDING)
            .where(MediaFile.media_category == MEDIA_CATEGORY_EVENT)
            .order_by(MediaFile.uploaded_at.asc())
            .limit(limit * 3)
        )
    )
    queued = 0
    failed = 0
    skipped = 0
    for media in rows:
        pending_since = None
        try:
            snap = json.loads(media.watermark_config_snapshot or "{}")
            raw_ps = snap.get("pending_since")
            if raw_ps:
                pending_since = datetime.fromisoformat(str(raw_ps).replace("Z", "+00:00"))
        except Exception:
            pending_since = None
        age_ref = pending_since or media.uploaded_at
        if age_ref is not None and age_ref.tzinfo is None:
            age_ref = age_ref.replace(tzinfo=timezone.utc)
        if age_ref is not None and age_ref > cutoff:
            skipped += 1
            continue

        attempts = _recovery_attempts(media.watermark_config_snapshot)
        if attempts >= MAX_RECOVERY_ATTEMPTS:
            media.watermark_status = WATERMARK_FAILED
            try:
                data = json.loads(media.watermark_config_snapshot or "{}")
            except json.JSONDecodeError:
                data = {}
            data["error"] = "Stale pending watermark exceeded recovery attempts"
            data["recovery_attempts"] = attempts
            media.watermark_config_snapshot = json.dumps(data, separators=(",", ":"))
            db.commit()
            failed += 1
            continue

        try:
            data = json.loads(media.watermark_config_snapshot or "{}")
        except json.JSONDecodeError:
            data = {}
        data["recovery_attempts"] = attempts + 1
        data["pending_since"] = now.isoformat()
        media.watermark_config_snapshot = json.dumps(data, separators=(",", ":"))
        db.commit()
        schedule_media_watermark(media.id, force=False)
        queued += 1
        if queued >= limit:
            break

    return {"queued": queued, "failed": failed, "skipped": skipped}


def run_startup_watermark_recovery() -> None:
    """Best-effort stale pending recovery (safe to call from app lifespan).

    Gated by ``env_isolation.watermark_startup_recovery_allowed`` so a local
    process with an accidentally reused production ``.env`` cannot mutate
    remote pending rows. Pytest never auto-runs this path.
    """
    from app.env_isolation import watermark_startup_recovery_allowed

    if not watermark_startup_recovery_allowed(settings_obj=settings):
        logger.info("Skipping watermark startup recovery (environment isolation gate).")
        return
    db = SessionLocal()
    try:
        stats = recover_stale_pending_watermarks(db)
        if stats["queued"] or stats["failed"]:
            logger.info("Watermark stale recovery: %s", stats)
    except Exception:
        logger.exception("Watermark startup recovery failed")
    finally:
        db.close()
