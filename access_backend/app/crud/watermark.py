"""CRUD for watermark logos, settings, and per-request selections."""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.documentation_request_watermark_logo import DocumentationRequestWatermarkLogo
from app.models.watermark_constants import (
    ACCESS_LOGO_SLUG,
    LOGO_ALLOWED_EXT,
    LOGO_MAX_BYTES,
    LOGO_MAX_EDGE_PX,
    LOGO_MIN_EDGE_PX,
    PLACEMENT_BOTTOM_RIGHT,
    USTP_LOGO_SLUG,
    WATERMARK_PLACEMENTS,
)
from app.models.watermark_logo import WatermarkLogo
from app.models.watermark_settings import WatermarkSettings

logger = logging.getLogger(__name__)

SETTINGS_ROW_ID = 1

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ACCESS_ASSET_CANDIDATES = (
    _REPO_ROOT / "assets" / "images" / "access_logo.png",
    _REPO_ROOT / "admin-web" / "public" / "access_logo.png",
    _REPO_ROOT / "admin-web" / "public" / "images" / "access-logo.png",
)
_USTP_ASSET_CANDIDATES = (
    _REPO_ROOT / "assets" / "images" / "ustp-logo.png",
    _REPO_ROOT / "admin-web" / "public" / "images" / "ustp-logo.png",
)


def _watermarks_dir() -> Path:
    path = Path(settings.upload_dir) / "watermarks"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _copy_builtin_asset(candidates: tuple[Path, ...], dest_name: str) -> str:
    dest = _watermarks_dir() / dest_name
    if not dest.exists():
        for src in candidates:
            if src.is_file():
                shutil.copy2(src, dest)
                break
        else:
            # Official asset not found — log a clear error so this is never silent.
            logger.error(
                "Official watermark asset %r was not found in any candidate path: %s. "
                "Seeding a synthetic 64x64 placeholder. "
                "Upload the official logo via /api/admin/watermark/logos to replace it.",
                dest_name,
                [str(c) for c in candidates],
            )
            # Minimal transparent 64x64 PNG so the row is valid even without assets.
            from io import BytesIO

            from PIL import Image

            buf = BytesIO()
            Image.new("RGBA", (64, 64), (0, 82, 212, 255)).save(buf, format="PNG")
            dest.write_bytes(buf.getvalue())
    return f"/uploads/watermarks/{dest_name}"


def ensure_builtin_logos(db: Session) -> None:
    """Seed ACCESS (mandatory) and USTP (optional) logos when missing."""
    access = db.scalar(select(WatermarkLogo).where(WatermarkLogo.slug == ACCESS_LOGO_SLUG))
    if access is None:
        db.add(
            WatermarkLogo(
                slug=ACCESS_LOGO_SLUG,
                display_name="ACCESS",
                file_url=_copy_builtin_asset(_ACCESS_ASSET_CANDIDATES, "access_logo.png"),
                kind="access",
                is_builtin=True,
                is_enabled=True,
            )
        )
    ustp = db.scalar(select(WatermarkLogo).where(WatermarkLogo.slug == USTP_LOGO_SLUG))
    if ustp is None:
        db.add(
            WatermarkLogo(
                slug=USTP_LOGO_SLUG,
                display_name="USTP",
                file_url=_copy_builtin_asset(_USTP_ASSET_CANDIDATES, "ustp_logo.png"),
                kind="organization",
                is_builtin=True,
                is_enabled=True,
            )
        )
    db.commit()


def get_or_create_settings(db: Session) -> WatermarkSettings:
    row = db.get(WatermarkSettings, SETTINGS_ROW_ID)
    if row is None:
        row = WatermarkSettings(id=SETTINGS_ROW_ID)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def settings_payload(db: Session) -> dict:
    ensure_builtin_logos(db)
    row = get_or_create_settings(db)
    return {
        "enabled": bool(row.enabled),
        "placement": row.placement or PLACEMENT_BOTTOM_RIGHT,
        "logo_diameter_px": int(row.logo_diameter_px or 96),
        "spacing_px": int(row.spacing_px or 12),
        "margin_px": int(row.margin_px or 24),
        "opacity": float(row.opacity if row.opacity is not None else 0.92),
        "show_circle_border": bool(row.show_circle_border),
        "circle_background": bool(row.circle_background),
        "access_mandatory": True,
    }


def update_settings(db: Session, data: dict, *, admin_id: int | None) -> WatermarkSettings:
    row = get_or_create_settings(db)
    if "enabled" in data and data["enabled"] is not None:
        row.enabled = bool(data["enabled"])
    if "placement" in data and data["placement"]:
        placement = str(data["placement"]).strip().lower()
        if placement not in WATERMARK_PLACEMENTS:
            raise ValueError("Invalid watermark placement.")
        row.placement = placement
    if "logo_diameter_px" in data and data["logo_diameter_px"] is not None:
        diameter = int(data["logo_diameter_px"])
        if diameter < 48 or diameter > 256:
            raise ValueError("Logo diameter must be between 48 and 256 pixels.")
        row.logo_diameter_px = diameter
    if "spacing_px" in data and data["spacing_px"] is not None:
        spacing = int(data["spacing_px"])
        if spacing < 4 or spacing > 64:
            raise ValueError("Spacing must be between 4 and 64 pixels.")
        row.spacing_px = spacing
    if "margin_px" in data and data["margin_px"] is not None:
        margin = int(data["margin_px"])
        if margin < 8 or margin > 128:
            raise ValueError("Margin must be between 8 and 128 pixels.")
        row.margin_px = margin
    if "opacity" in data and data["opacity"] is not None:
        opacity = float(data["opacity"])
        if opacity < 0.3 or opacity > 1.0:
            raise ValueError("Opacity must be between 0.3 and 1.0.")
        row.opacity = opacity
    if "show_circle_border" in data and data["show_circle_border"] is not None:
        row.show_circle_border = bool(data["show_circle_border"])
    if "circle_background" in data and data["circle_background"] is not None:
        row.circle_background = bool(data["circle_background"])
    row.updated_at = datetime.now(timezone.utc)
    row.updated_by = admin_id
    db.commit()
    db.refresh(row)
    return row


def logo_public_url(file_url: str | None) -> str:
    return (file_url or "").strip()


def logo_payload(logo: WatermarkLogo) -> dict:
    return {
        "id": logo.id,
        "slug": logo.slug,
        "display_name": logo.display_name,
        "file_url": logo_public_url(logo.file_url),
        "kind": logo.kind,
        "is_builtin": bool(logo.is_builtin),
        "is_enabled": bool(logo.is_enabled),
        "deletable": not bool(logo.is_builtin) and logo.slug != ACCESS_LOGO_SLUG,
        "can_disable": logo.slug != ACCESS_LOGO_SLUG,
    }


def list_logos(db: Session, *, include_disabled: bool = True) -> list[WatermarkLogo]:
    ensure_builtin_logos(db)
    q = select(WatermarkLogo).order_by(WatermarkLogo.kind.asc(), WatermarkLogo.display_name.asc())
    if not include_disabled:
        q = q.where(WatermarkLogo.is_enabled.is_(True))
    return list(db.scalars(q))


def get_logo(db: Session, logo_id: int) -> WatermarkLogo | None:
    return db.get(WatermarkLogo, logo_id)


def get_logo_by_slug(db: Session, slug: str) -> WatermarkLogo | None:
    return db.scalar(select(WatermarkLogo).where(WatermarkLogo.slug == slug.strip().lower()))


def validate_and_store_logo_bytes(content: bytes, filename: str) -> tuple[str, str]:
    """Validate image bytes with Pillow and write under uploads/watermarks/.

    Returns (public_path, ext).
    """
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    ext = Path(filename or "").suffix.lower()
    if ext == ".jpeg":
        ext = ".jpg"
    if ext not in LOGO_ALLOWED_EXT:
        raise ValueError("Logo must be PNG, JPG, or WEBP.")
    if not content or len(content) > LOGO_MAX_BYTES:
        raise ValueError("Logo must be 5 MB or smaller.")

    try:
        with Image.open(BytesIO(content)) as im:
            im.load()
            fmt = (im.format or "").upper()
            w, h = im.size
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Invalid or corrupted image file.") from exc

    allowed_fmt = {"PNG", "JPEG", "WEBP"}
    if fmt not in allowed_fmt:
        raise ValueError("Unsupported image format. Use PNG, JPG, or WEBP.")
    if w < LOGO_MIN_EDGE_PX or h < LOGO_MIN_EDGE_PX:
        raise ValueError(f"Logo is too small (min {LOGO_MIN_EDGE_PX}px).")
    if w > LOGO_MAX_EDGE_PX or h > LOGO_MAX_EDGE_PX:
        raise ValueError(f"Logo is too large (max {LOGO_MAX_EDGE_PX}px on any side).")

    # Prefer PNG storage for transparency when source is PNG.
    store_ext = ".png" if fmt == "PNG" else (".webp" if fmt == "WEBP" else ".jpg")
    out_name = f"logo_{uuid.uuid4().hex}{store_ext}"
    dest = _watermarks_dir() / out_name
    if store_ext == ext or fmt == "JPEG" and store_ext == ".jpg":
        dest.write_bytes(content)
    else:
        with Image.open(BytesIO(content)) as im:
            if store_ext == ".png":
                im.convert("RGBA").save(dest, format="PNG", optimize=True)
            elif store_ext == ".webp":
                im.save(dest, format="WEBP", quality=90)
            else:
                im.convert("RGB").save(dest, format="JPEG", quality=92)
    return f"/uploads/watermarks/{out_name}", store_ext


def _slugify(name: str) -> str:
    raw = "".join(ch.lower() if ch.isalnum() else "-" for ch in (name or "").strip())
    while "--" in raw:
        raw = raw.replace("--", "-")
    raw = raw.strip("-")[:60] or f"logo-{uuid.uuid4().hex[:8]}"
    if raw in (ACCESS_LOGO_SLUG, USTP_LOGO_SLUG):
        raw = f"{raw}-{uuid.uuid4().hex[:6]}"
    return raw


def create_logo(
    db: Session,
    *,
    display_name: str,
    content: bytes,
    filename: str,
    admin_id: int | None,
) -> WatermarkLogo:
    ensure_builtin_logos(db)
    name = (display_name or "").strip()
    if len(name) < 2 or len(name) > 120:
        raise ValueError("Display name must be 2–120 characters.")
    file_url, _ = validate_and_store_logo_bytes(content, filename)
    slug = _slugify(name)
    # Ensure unique slug
    base = slug
    n = 1
    while get_logo_by_slug(db, slug) is not None:
        slug = f"{base}-{n}"
        n += 1
    row = WatermarkLogo(
        slug=slug,
        display_name=name,
        file_url=file_url,
        kind="organization",
        is_builtin=False,
        is_enabled=True,
        uploaded_by=admin_id,
        updated_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_logo(
    db: Session,
    logo: WatermarkLogo,
    *,
    display_name: str | None = None,
    is_enabled: bool | None = None,
) -> WatermarkLogo:
    if logo.slug == ACCESS_LOGO_SLUG:
        if is_enabled is False:
            raise ValueError("The ACCESS logo cannot be disabled.")
    if display_name is not None:
        name = display_name.strip()
        if len(name) < 2 or len(name) > 120:
            raise ValueError("Display name must be 2–120 characters.")
        logo.display_name = name
    if is_enabled is not None:
        if logo.slug == ACCESS_LOGO_SLUG and not is_enabled:
            raise ValueError("The ACCESS logo cannot be disabled.")
        logo.is_enabled = bool(is_enabled)
    logo.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(logo)
    return logo


def logo_in_use(db: Session, logo_id: int) -> bool:
    row = db.scalar(
        select(DocumentationRequestWatermarkLogo.id)
        .where(DocumentationRequestWatermarkLogo.logo_id == logo_id)
        .limit(1)
    )
    return row is not None


def delete_logo(db: Session, logo: WatermarkLogo) -> None:
    if logo.is_builtin or logo.slug == ACCESS_LOGO_SLUG:
        raise ValueError("Built-in logos cannot be deleted.")
    if logo_in_use(db, logo.id):
        raise ValueError("Logo is selected on one or more events. Remove it from those events first.")
    path = logo.file_url or ""
    db.delete(logo)
    db.commit()
    if path.startswith("/uploads/watermarks/"):
        local = Path(settings.upload_dir) / path.removeprefix("/uploads/")
        try:
            if local.is_file():
                local.unlink()
        except OSError:
            logger.warning("Failed to delete watermark logo file %s", local)


def list_request_optional_logo_ids(db: Session, request_id: int) -> list[int]:
    rows = list(
        db.scalars(
            select(DocumentationRequestWatermarkLogo.logo_id).where(
                DocumentationRequestWatermarkLogo.request_id == request_id
            )
        )
    )
    return [int(x) for x in rows]


def set_request_optional_logos(
    db: Session, request_id: int, logo_ids: list[int]
) -> list[WatermarkLogo]:
    ensure_builtin_logos(db)
    unique_ids = []
    seen: set[int] = set()
    for lid in logo_ids:
        if lid in seen:
            continue
        seen.add(lid)
        unique_ids.append(int(lid))

    logos: list[WatermarkLogo] = []
    for lid in unique_ids:
        logo = get_logo(db, lid)
        if logo is None:
            raise ValueError(f"Logo {lid} was not found.")
        if logo.slug == ACCESS_LOGO_SLUG:
            # ACCESS is always applied; ignore if client sends it.
            continue
        if not logo.is_enabled:
            raise ValueError(f"Logo '{logo.display_name}' is disabled.")
        logos.append(logo)

    db.execute(
        delete(DocumentationRequestWatermarkLogo).where(
            DocumentationRequestWatermarkLogo.request_id == request_id
        )
    )
    for logo in logos:
        db.add(
            DocumentationRequestWatermarkLogo(request_id=request_id, logo_id=logo.id)
        )
    db.commit()
    return logos


def request_watermark_payload(db: Session, request_id: int) -> dict:
    ensure_builtin_logos(db)
    access = get_logo_by_slug(db, ACCESS_LOGO_SLUG)
    selected_ids = list_request_optional_logo_ids(db, request_id)
    selected = []
    if selected_ids:
        selected = list(
            db.scalars(
                select(WatermarkLogo).where(WatermarkLogo.id.in_(selected_ids))
            )
        )
    available = [logo_payload(l) for l in list_logos(db, include_disabled=False)]
    return {
        "request_id": request_id,
        "access_logo": logo_payload(access) if access else None,
        "selected_optional_logo_ids": selected_ids,
        "selected_optional_logos": [logo_payload(l) for l in selected],
        "available_logos": available,
        "settings": settings_payload(db),
    }


def resolve_logos_for_request(db: Session, request_id: int | None) -> list[WatermarkLogo]:
    """ACCESS first, then enabled optional logos selected for the request."""
    ensure_builtin_logos(db)
    out: list[WatermarkLogo] = []
    access = get_logo_by_slug(db, ACCESS_LOGO_SLUG)
    if access is not None:
        out.append(access)
    if request_id is None:
        return out
    optional_ids = list_request_optional_logo_ids(db, request_id)
    if not optional_ids:
        return out
    rows = list(
        db.scalars(
            select(WatermarkLogo)
            .where(WatermarkLogo.id.in_(optional_ids))
            .where(WatermarkLogo.is_enabled.is_(True))
            .where(WatermarkLogo.slug != ACCESS_LOGO_SLUG)
        )
    )
    # Preserve selection order
    by_id = {r.id: r for r in rows}
    for lid in optional_ids:
        logo = by_id.get(lid)
        if logo is not None:
            out.append(logo)
    return out


CAPTIONED_TEMPLATE_VERSIONS = ("v14", "v15")


def caption_snapshot_metadata(db: Session, request_id: int | None) -> dict:
    """Event title/date/venue as rendered in fixed-template captions ({} when unknown)."""
    if request_id is None:
        return {}
    try:
        from app.models.documentation_request import DocumentationRequest

        dr = db.scalar(select(DocumentationRequest).where(DocumentationRequest.id == request_id))
    except Exception:
        return {}
    if dr is None:
        return {}
    return {
        "title": dr.title or "",
        "event_date": dr.event_date.isoformat() if dr.event_date else None,
        "venue": dr.venue or None,
    }


def build_config_snapshot(
    db: Session,
    *,
    request_id: int | None,
    logos: list[WatermarkLogo],
    template_version: str = "legacy",
) -> str:
    """Record the inputs of one watermark render.

    Caption and USTP branding are recorded only for the fixed templates that draw
    them; legacy renders store ``{"applied": false}`` for both. The caption is
    informational: changing event details never regenerates a ready derivative.
    """
    s = settings_payload(db)
    if template_version in CAPTIONED_TEMPLATE_VERSIONS:
        caption = {"applied": True, **caption_snapshot_metadata(db, request_id)}
        ustp_branding = {"applied": True, "source": f"fixed_template_{template_version}"}
    else:
        caption = {"applied": False}
        ustp_branding = {"applied": False}
    return json.dumps(
        {
            "request_id": request_id,
            "settings": s,
            "logos": [
                {"id": l.id, "slug": l.slug, "display_name": l.display_name}
                for l in logos
            ],
            "template_version": template_version,
            "caption": caption,
            "ustp_branding": ustp_branding,
        },
        separators=(",", ":"),
    )
