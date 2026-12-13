"""Server-side event photo watermarking (Pillow circular logo frames).

Display contract
----------------
* Database column ``media_files.file_url`` always stores the **original** upload.
* Database column ``media_files.watermarked_file_url`` stores the **derivative** only.
* Serialized API field ``file_url`` on gallery / event-media / admin media lists is the
  **preferred display URL** (watermarked when status is ``ready``, otherwise original).
  Admin responses also include ``original_file_url`` for explicit "View Original".
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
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
    from PIL import Image, ImageDraw, ImageOps
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageOps = None  # type: ignore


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
) -> bytes:
    assert Image is not None
    base = _open_rgba(photo_bytes)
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


def _snapshot_dict(db: Session, *, request_id: int | None, logos: list) -> dict:
    raw = watermark_crud.build_config_snapshot(db, request_id=request_id, logos=logos)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _configs_equivalent(existing: str | None, desired: dict) -> bool:
    try:
        cur = json.loads(existing or "{}")
    except json.JSONDecodeError:
        return False
    # Compare stable watermark inputs only (ignore recovery bookkeeping).
    return cur.get("logos") == desired.get("logos") and cur.get("settings") == desired.get(
        "settings"
    )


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
    desired = _snapshot_dict(db, request_id=media.request_id, logos=logos)

    if (
        not force
        and (media.watermark_status or "").strip().lower() == WATERMARK_READY
        and (media.watermarked_file_url or "").strip()
        and _configs_equivalent(media.watermark_config_snapshot, desired)
        and derivative_blob_available(media.watermarked_file_url)
    ):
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
        )
        stored = store_watermarked_bytes(wm_bytes, media_id=media.id)
        if not stored:
            raise RuntimeError("Failed to store watermarked derivative")
        old = media.watermarked_file_url
        media.watermarked_file_url = stored
        media.watermark_status = WATERMARK_READY
        media.watermark_config_snapshot = json.dumps(desired, separators=(",", ":"))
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
    if (
        (media.watermark_status or "").strip().lower() == WATERMARK_READY
        and (media.watermarked_file_url or "").strip()
    ):
        return media.watermarked_file_url.strip()
    return (media.file_url or "").strip()


def original_media_file_url(media: MediaFile) -> str:
    """Always the database original."""
    return (media.file_url or "").strip()


def resolve_stream_source_url(media: MediaFile, *, variant: str = "display") -> str:
    """Pick blob URL for JWT stream endpoints.

    * ``display`` (default): watermarked when ready for event photos; videos always original.
    * ``original``: always DB ``file_url``.
    """
    v = (variant or "display").strip().lower()
    if v == "original":
        return original_media_file_url(media)
    ft = (media.file_type or "").strip().lower()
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
