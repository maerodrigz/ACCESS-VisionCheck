"""Admin watermark logo library, settings, and per-request selection."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.crud import documentation_request as request_crud
from app.crud import watermark as watermark_crud
from app.database import get_db
from app.models.user import User
from app.services.event_photo_watermark import process_media_watermark
from app.crud import media as media_crud

router = APIRouter(prefix="/admin/watermark", tags=["Watermark"])


class WatermarkSettingsBody(BaseModel):
    enabled: bool | None = None
    placement: str | None = None
    logo_diameter_px: int | None = None
    spacing_px: int | None = None
    margin_px: int | None = None
    opacity: float | None = None
    show_circle_border: bool | None = None
    circle_background: bool | None = None


class LogoUpdateBody(BaseModel):
    display_name: str | None = Field(None, max_length=120)
    is_enabled: bool | None = None


class RequestLogosBody(BaseModel):
    logo_ids: list[int] = Field(default_factory=list)


@router.get("/settings")
def get_watermark_settings(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return watermark_crud.settings_payload(db)


@router.patch("/settings")
def patch_watermark_settings(
    body: WatermarkSettingsBody,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    try:
        watermark_crud.update_settings(db, body.model_dump(exclude_unset=True), admin_id=admin.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Watermark settings saved.", **watermark_crud.settings_payload(db)}


@router.get("/logos")
def list_watermark_logos(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    logos = watermark_crud.list_logos(db, include_disabled=True)
    return {
        "logos": [watermark_crud.logo_payload(l) for l in logos],
        "settings": watermark_crud.settings_payload(db),
    }


@router.post("/logos")
async def upload_watermark_logo(
    file: UploadFile = File(...),
    display_name: str = Form(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    content = await file.read()
    try:
        row = watermark_crud.create_logo(
            db,
            display_name=display_name,
            content=content,
            filename=file.filename or "logo.png",
            admin_id=admin.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Logo uploaded.", "logo": watermark_crud.logo_payload(row)}


@router.patch("/logos/{logo_id}")
def patch_watermark_logo(
    logo_id: int,
    body: LogoUpdateBody,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    logo = watermark_crud.get_logo(db, logo_id)
    if logo is None:
        raise HTTPException(status_code=404, detail="Logo not found.")
    try:
        row = watermark_crud.update_logo(
            db,
            logo,
            display_name=body.display_name,
            is_enabled=body.is_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Logo updated.", "logo": watermark_crud.logo_payload(row)}


@router.delete("/logos/{logo_id}")
def delete_watermark_logo(
    logo_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    logo = watermark_crud.get_logo(db, logo_id)
    if logo is None:
        raise HTTPException(status_code=404, detail="Logo not found.")
    try:
        watermark_crud.delete_logo(db, logo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Logo deleted."}


@router.get("/requests/{request_id}")
def get_request_watermark(
    request_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    req = request_crud.get(db, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Documentation request not found.")
    return watermark_crud.request_watermark_payload(db, request_id)


@router.put("/requests/{request_id}/logos")
def put_request_watermark_logos(
    request_id: int,
    body: RequestLogosBody,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    req = request_crud.get(db, request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Documentation request not found.")
    try:
        logos = watermark_crud.set_request_optional_logos(db, request_id, body.logo_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "message": "Event watermark logos saved.",
        **watermark_crud.request_watermark_payload(db, request_id),
        "saved_count": len(logos),
    }


@router.post("/media/{media_id}/retry")
def retry_media_watermark(
    media_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Explicit Admin retry: regenerates the derivative even when already ready."""
    media = media_crud.get(db, media_id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found.")
    process_media_watermark(db, media_id, force=True)
    media = media_crud.get(db, media_id)
    return {
        "message": "Watermark processing finished.",
        "media_id": media_id,
        "watermark_status": getattr(media, "watermark_status", None),
        "watermarked_file_url": getattr(media, "watermarked_file_url", None),
        "original_file_url": getattr(media, "file_url", None),
    }


@router.post("/recover-stale")
def recover_stale_watermarks(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Admin-only: ``POST /api/admin/watermark/recover-stale``.

    Not mounted at ``/api/watermark/recover-stale``. Uses the connected
    application database only; production impact requires a production-wired
    server and an Admin session.
    """
    from app.services.event_photo_watermark import recover_stale_pending_watermarks

    stats = recover_stale_pending_watermarks(db)
    return {"message": "Stale watermark recovery finished.", **stats}
