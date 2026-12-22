"""Media uploads and repository."""

import asyncio
import logging
import mimetypes
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import Date, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_approved
from app.models.enums import RoleName
from app.crud import media as media_crud
from app.crud.media import EvaluationDuplicateUploadError
from app.crud import system_settings as settings_crud
from app.database import get_db
from app.models.media_file import MediaFile
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_NOT_APPLICABLE,
    APPROVAL_PENDING,
    FB_NOT_PUBLISHED,
    MEDIA_CATEGORY_EVENT,
    MEDIA_CATEGORY_EVALUATION,
)
from app.models.user import User
from app.schemas.member_api import MediaEvaluateOut, MediaOut
from app.services.deferred_media_pipeline import media_processing_status, schedule_deferred_media_evaluation
from app.services.upload_bytes_cache import stash_evaluation_upload
from app.services.member_score_release import member_may_view_scores
from app.services.media_evaluator import evaluate_bytes
from app.services.media_upload_config import (
    assert_evaluation_video_duration,
    evaluation_rules,
    is_allowed_extension,
    is_video_extension,
    rules_for_category,
)
from app.services.media_file_hash import (
    EVALUATION_DUPLICATE_UPLOAD_MESSAGE,
    sha256_hex,
)
from app.services.supabase_storage import member_list_file_url, normalize_supabase_storage_url
from app.config import settings

router = APIRouter(prefix="/media", tags=["Media"])


def _replacement_error_http(exc) -> HTTPException:
    from app.crud.submission_chain import ReplacementUploadError

    if isinstance(exc, ReplacementUploadError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        )
    raise exc


def _raise_evaluation_duplicate() -> None:
    raise HTTPException(status_code=409, detail=EVALUATION_DUPLICATE_UPLOAD_MESSAGE)


def _ensure_upload_dir() -> Path:
    from app.config import settings

    path = Path(settings.upload_dir)
    path.mkdir(parents=True, exist_ok=True)
    (path / "images").mkdir(exist_ok=True)
    (path / "videos").mkdir(exist_ok=True)
    return path


def _member_evaluations_today(db: Session, user_id: int) -> int:
    return media_crud.count_member_evaluations_today(db, user_id)


def _raise_daily_evaluation_limit(daily_limit: int) -> None:
    raise HTTPException(
        status_code=429,
        detail=f"Daily evaluation limit reached ({daily_limit} uploads per day).",
    )


def _enforce_evaluation_daily_quota_after_insert(
    db: Session,
    *,
    user_id: int,
    daily_limit: int,
    row: MediaFile,
    stored_url: str | None,
) -> None:
    """Close race where concurrent uploads pass the pre-insert count check."""
    if _member_evaluations_today(db, user_id) <= daily_limit:
        return
    media_crud.discard_stored_upload_blob(stored_url)
    try:
        media_crud.delete_media(db, row)
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to roll back media_id=%s after daily quota race", row.id
        )
    db.flush()
    _raise_daily_evaluation_limit(daily_limit)


def _validate_upload_file(db: Session, ext: str, content: bytes, media_category: str) -> None:
    if not is_allowed_extension(db, ext, media_category):
        rules = rules_for_category(db, media_category)
        allowed = sorted(
            set(rules["allowed_image_formats"]) | set(rules["allowed_video_formats"])
        )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type. Allowed extensions: {', '.join(allowed)}",
        )
    rules = rules_for_category(db, media_category)
    max_bytes = int(rules["max_upload_mb"]) * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds {rules['max_upload_mb']}MB limit for this workflow.",
        )
    if not content:
        raise HTTPException(status_code=400, detail="Empty file.")


def _media_out(m, base_url: str | None = None) -> MediaOut:
    ev = m.evaluations[-1] if m.evaluations else None
    ai = m.ai_detection_results[-1] if m.ai_detection_results else None
    import json

    criteria = {}
    if ev and ev.criteria_json:
        try:
            criteria = json.loads(ev.criteria_json)
        except (ValueError, TypeError):
            criteria = {}

    review_status = ai.review_status if ai else None
    show_scores = member_may_view_scores(criteria, review_status)

    storage_removed = getattr(m, "storage_removed_at", None) is not None
    # Response file_url is the preferred display URL. DB column media_files.file_url
    # remains the original; event photos prefer the watermarked derivative when ready.
    from app.services.event_photo_watermark import display_media_file_url

    display_src = display_media_file_url(m) if not storage_removed else (m.file_url or "")
    url = member_list_file_url(display_src, storage_removed=storage_removed)
    if base_url and url.startswith("/"):
        url = f"{base_url}{url}"
    return MediaOut(
        id=m.id,
        uploaded_by=m.uploaded_by,
        request_id=m.request_id,
        file_name=m.file_name,
        file_type=m.file_type,
        file_url=url,
        uploaded_at=m.uploaded_at,
        overall_score=ev.overall_score if ev and show_scores else 0.0 if ev else None,
        ai_detected=ai.detection_result == "ai_generated" if ai else False,
        ai_probability=ai.ai_probability if ai else None,
        feedback=ev.feedback if ev and show_scores else None,
        processing_status=media_processing_status(m),
        storage_removed=storage_removed,
    )


@router.delete("/{media_id}/storage")
def remove_practice_media_storage(
    media_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    """Member: free Supabase/disk space. Evaluation scores and ranking XP are kept."""
    m = media_crud.get(db, media_id)
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    if m.uploaded_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can only remove your own uploads.")
    try:
        m = media_crud.remove_practice_storage_only(db, m)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        logging.getLogger(__name__).warning(
            "Practice storage blob delete failed after gallery hide media_id=%s",
            media_id,
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "The photo or video is hidden from your gallery, "
                "but cloud storage could not be deleted. Try again."
            ),
        ) from exc
    return _media_out(m)


@router.get("", response_model=list[MediaOut])
def list_media(
    file_type: str | None = None,
    search: str | None = None,
    mine: bool = False,
    request_id: int | None = None,
    media_category: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    uploaded_by = current_user.id if mine else None
    items = media_crud.list_media(
        db,
        uploaded_by=uploaded_by,
        file_type=file_type,
        search=search,
        request_id=request_id,
        media_category=media_category,
        include_storage_removed=False,
    )
    if current_user.role.role_name != RoleName.ADMIN:
        items = [
            m for m in items
            if m.media_category != MEDIA_CATEGORY_EVALUATION
            or m.uploaded_by == current_user.id
        ]
    return [_media_out(m) for m in items]


def _member_may_stream_media(user: User, media: MediaFile) -> bool:
    if user.role.role_name == RoleName.ADMIN:
        return True
    if media.uploaded_by == user.id:
        return True
    return (
        media.media_category == MEDIA_CATEGORY_EVENT
        and media.approval_status == APPROVAL_APPROVED
    )


def _stream_content_type(file_name: str, file_type: str | None) -> str:
    ft = (file_type or "").strip().lower()
    if ft.startswith("video") or "video" in ft:
        return "video/mp4"
    if ft.startswith("image") or ft in ("photo", "picture"):
        guessed, _ = mimetypes.guess_type(file_name or "")
        return guessed or "image/jpeg"
    guessed, _ = mimetypes.guess_type(file_name or "")
    return guessed or "application/octet-stream"


@router.get("/{media_id}/stream")
def stream_member_media(
    media_id: int,
    variant: str = Query(
        "display",
        description="Member streams are display-only. original is rejected; use Admin stream for originals.",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    """JWT-protected stream for Flutter thumbnails (img/video cannot use supabase-ref).

    Members always receive the display variant (watermarked when ready). Requesting
    ``variant=original`` is rejected so Members cannot bypass watermarks.
    Videos always stream the original recording. Admin "View Original" uses
    ``GET /api/admin/media/{id}/stream?variant=original``.
    """
    from app.services.event_photo_watermark import resolve_stream_source_url
    from app.services.media_file_bytes import local_media_path, read_media_file_bytes

    media = media_crud.get(db, media_id)
    if not media or not media.file_url or media.storage_removed_at is not None:
        raise HTTPException(status_code=404, detail="Media not found")
    if not _member_may_stream_media(current_user, media):
        raise HTTPException(status_code=404, detail="Media not found")

    from app.services.media_stream_response import (
        file_response_from_bytes,
        stream_suffix_for_content_type,
    )

    raw_variant = (variant or "display").strip().lower()
    if raw_variant in ("", "display"):
        stream_variant = "display"
    elif raw_variant == "original":
        raise HTTPException(
            status_code=403,
            detail="Members cannot stream the original image. Use the display variant.",
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid variant. Members may only use variant=display.",
        )

    source = resolve_stream_source_url(media, variant=stream_variant)
    file_url = normalize_supabase_storage_url(source)
    content_type = _stream_content_type(media.file_name, media.file_type)
    local = local_media_path(file_url)
    if local is not None:
        # Starlette FileResponse honors Range → 206 for seeking / pause-resume.
        return FileResponse(
            local,
            media_type=content_type,
            filename=media.file_name or local.name,
            headers={"Cache-Control": "private, max-age=120"},
        )

    # Private Supabase (or other HTTPS): short-lived signed URL redirect. Client
    # must follow Location without forwarding the JWT (signed URL is the auth).
    if file_url.startswith("http://") or file_url.startswith("https://"):
        return RedirectResponse(url=file_url, status_code=307)

    content = read_media_file_bytes(source, timeout=120.0)
    if not content:
        raise HTTPException(status_code=404, detail="Media file unavailable")

    return file_response_from_bytes(
        content,
        media_type=content_type,
        filename=media.file_name,
        suffix=stream_suffix_for_content_type(content_type, media.file_name),
    )


@router.get("/{media_id}", response_model=MediaOut)
def get_media(
    media_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    m = media_crud.get(db, media_id)
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    if (
        m.media_category == MEDIA_CATEGORY_EVALUATION
        and m.uploaded_by != current_user.id
        and current_user.role.role_name != RoleName.ADMIN
    ):
        raise HTTPException(status_code=404, detail="Media not found")
    return _media_out(m)


@router.post("/evaluate", response_model=MediaEvaluateOut)
async def evaluate_media(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    """Quality preview: MUSIQ worker + FFmpeg (no DB save, no authenticity model). Gemini via POST /ai/media-evaluation-feedback."""
    _ = current_user
    if not settings_crud.is_ai_media_evaluation_enabled(db):
        raise HTTPException(
            status_code=503,
            detail="AI media evaluation is disabled by the system administrator.",
        )
    ext = Path(file.filename or "").suffix.lower()
    content = await file.read()
    _validate_upload_file(db, ext, content, MEDIA_CATEGORY_EVALUATION)
    is_video = is_video_extension(db, ext, MEDIA_CATEGORY_EVALUATION)
    if is_video:
        assert_evaluation_video_duration(db, ext, content)

    payload = await asyncio.to_thread(
        evaluate_bytes,
        content,
        file_name=file.filename or "upload",
        include_authenticity=False,
    )
    if payload is None:
        raise HTTPException(
            status_code=422,
            detail="Quality evaluation could not be completed. No measured score was produced.",
        )

    return MediaEvaluateOut(
        evaluation=payload,
        media_type="video" if is_video else "photo",
        scoring_engine=payload.get(
            "scoring_engine",
            "musiq-worker+opencv+color-heuristics",
        ),
    )


@router.post("/upload", response_model=MediaOut)
async def upload_media(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    request_id: int | None = Form(default=None),
    file_name: str | None = Form(None),
    evaluation_metadata: str | None = Form(None),
    cloud_file_url: str | None = Form(None),
    replaces_media_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    if replaces_media_id is not None:
        if not settings.replacement_upload_enabled:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "replacement_upload_disabled",
                    "message": "Linked replacement upload is not enabled.",
                },
            )
        if request_id is not None:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_replacement_target",
                    "message": "Replacement upload cannot be used for event documentation.",
                },
            )

    ext = Path(file.filename or "").suffix.lower()
    content = await file.read()

    from app.services.supabase_storage import is_supabase_storage_configured, supabase_max_upload_bytes

    if is_supabase_storage_configured() and len(content) > supabase_max_upload_bytes():
        limit = int(settings.supabase_max_upload_mb or 50)
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds storage limit ({limit}MB on Supabase). Use a smaller photo or shorter video.",
        )

    is_event = request_id is not None
    media_category = MEDIA_CATEGORY_EVENT if is_event else MEDIA_CATEGORY_EVALUATION
    _validate_upload_file(db, ext, content, media_category)
    is_video = is_video_extension(db, ext, media_category)
    if media_category == MEDIA_CATEGORY_EVALUATION and is_video:
        assert_evaluation_video_duration(db, ext, content)

    if is_event and request_id is not None:
        from app.services.event_documentation_upload_auth import (
            EventDocUploadAuthError,
            assert_event_documentation_upload_authorized,
        )

        try:
            assert_event_documentation_upload_authorized(
                db,
                user=current_user,
                request_id=request_id,
                is_video=is_video,
            )
        except EventDocUploadAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if media_category == MEDIA_CATEGORY_EVALUATION:
        from app.services.media_upload_config import assert_practice_media_title

        display_name = assert_practice_media_title(file_name)[:255]
    else:
        display_name = (file_name or file.filename or "upload").strip()[:255]
    file_type = "video" if is_video else "photo"

    # Event docs require admin approve/reject. Practice evaluations skip that gate.
    approval_status = (
        APPROVAL_PENDING if media_category == MEDIA_CATEGORY_EVENT else APPROVAL_NOT_APPLICABLE
    )
    evaluation_file_hash: str | None = None

    if media_category == MEDIA_CATEGORY_EVALUATION:
        if not settings_crud.is_ai_media_evaluation_enabled(db):
            raise HTTPException(
                status_code=503,
                detail="AI media evaluation is disabled by the system administrator.",
            )
        evaluation_file_hash = sha256_hex(content)
        try:
            media_crud.assert_member_evaluation_not_duplicate(
                db, user_id=current_user.id, file_hash=evaluation_file_hash
            )
        except EvaluationDuplicateUploadError:
            _raise_evaluation_duplicate()
        if replaces_media_id is not None:
            from app.crud.submission_chain import peek_replacement_target

            try:
                peek_replacement_target(
                    db, member_id=current_user.id, replaces_media_id=replaces_media_id
                )
            except Exception as exc:
                raise _replacement_error_http(exc) from exc

        eval_rules = evaluation_rules(db)
        daily_limit = int(eval_rules["max_files_per_day"])
        skip_daily_for_replacement = replaces_media_id is not None and settings.replacement_upload_enabled
        if not skip_daily_for_replacement and _member_evaluations_today(db, current_user.id) >= daily_limit:
            _raise_daily_evaluation_limit(daily_limit)

    from app.services.supabase_storage import is_supabase_storage_configured, upload_media_bytes as supabase_upload
    from app.services.firebase_storage import is_firebase_storage_configured, upload_media_bytes

    cloud = (cloud_file_url or "").strip()
    stored_url: str | None = None

    if is_supabase_storage_configured():
        sb_url = supabase_upload(
            content,
            file_name=display_name,
            folder="media",
            user_id=current_user.id,
        )
        if sb_url:
            # Store compact ref (sb_url) in DB; API responses resolve to HTTPS via normalize_supabase_storage_url.
            stored_url = sb_url.strip()
        else:
            logging.getLogger(__name__).warning(
                "Supabase upload failed; falling back to local disk storage."
            )
    elif cloud.startswith("https://"):
        # Only accept client-supplied HTTPS URLs from our configured Supabase host.
        from urllib.parse import urlparse

        from app.services.supabase_storage import is_supabase_storage_configured

        allowed_host = ""
        if is_supabase_storage_configured() and (settings.supabase_url or "").strip():
            allowed_host = (urlparse(settings.supabase_url.strip()).hostname or "").lower()
        cloud_host = (urlparse(cloud).hostname or "").lower()
        if allowed_host and cloud_host == allowed_host:
            stored_url = normalize_supabase_storage_url(cloud)
        else:
            logging.getLogger(__name__).warning(
                "Ignoring client cloud_file_url with unexpected host %s", cloud_host or "(none)"
            )
    else:
        if is_firebase_storage_configured():
            fb_url = upload_media_bytes(
                content,
                file_name=display_name,
                folder="media",
                user_id=current_user.id,
            )
            if fb_url:
                stored_url = fb_url

    if not stored_url:
        upload_root = _ensure_upload_dir()
        sub = "videos" if is_video else "images"
        filename = f"{uuid.uuid4().hex}{ext}"
        rel_path = f"{sub}/{filename}"
        dest = upload_root / rel_path
        dest.write_bytes(content)
        stored_url = f"/uploads/{rel_path}"

    create_payload: dict = {
        "uploaded_by": current_user.id,
        "request_id": request_id,
        "file_name": display_name,
        "file_type": file_type,
        "file_url": stored_url,
        "media_category": media_category,
        "approval_status": approval_status,
        "facebook_publish_status": FB_NOT_PUBLISHED,
    }
    if evaluation_file_hash is not None:
        create_payload["file_hash"] = evaluation_file_hash
    try:
        row = media_crud.create(db, create_payload)
    except EvaluationDuplicateUploadError:
        media_crud.discard_stored_upload_blob(stored_url)
        _raise_evaluation_duplicate()

    if (
        media_category == MEDIA_CATEGORY_EVALUATION
        and not skip_daily_for_replacement
    ):
        _enforce_evaluation_daily_quota_after_insert(
            db,
            user_id=current_user.id,
            daily_limit=daily_limit,
            row=row,
            stored_url=stored_url,
        )

    if media_category == MEDIA_CATEGORY_EVALUATION and replaces_media_id is None:
        from app.crud.submission_chain import ensure_submission_chain_for_evaluation

        ensure_submission_chain_for_evaluation(db, row)

    if replaces_media_id is not None and settings.replacement_upload_enabled:
        from app.crud.submission_chain import (
            ReplacementUploadError,
            attach_replacement_media,
            validate_replacement_target,
        )

        try:
            _, chain = validate_replacement_target(
                db,
                member_id=current_user.id,
                replaces_media_id=replaces_media_id,
            )
            attach_replacement_media(
                db,
                chain=chain,
                replacement=row,
                replaces_media_id=replaces_media_id,
            )
            db.commit()
        except ReplacementUploadError as exc:
            db.rollback()
            media_crud.discard_stored_upload_blob(stored_url)
            try:
                media_crud.delete_media(db, row)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Failed to delete orphan replacement media_id=%s", row.id
                )
            raise HTTPException(
                status_code=exc.status_code,
                detail={"code": exc.code, "message": exc.message},
            ) from exc
        except IntegrityError as exc:
            db.rollback()
            media_crud.discard_stored_upload_blob(stored_url)
            try:
                media_crud.delete_media(db, row)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Failed to delete orphan replacement media_id=%s after integrity conflict",
                    row.id,
                )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "replacement_already_active",
                    "message": "A replacement upload is already in progress for this chain.",
                },
            ) from exc

    row = media_crud.get(db, row.id)
    if is_event and request_id is not None:
        from app.services import notification_events as notify_events

        try:
            notify_events.notify_requestor_event_gallery_upload(db, request_id=request_id)
        except Exception:
            logging.getLogger(__name__).exception(
                "Requestor gallery notify failed for request %s", request_id
            )
        if (
            row is not None
            and current_user.role is not None
            and current_user.role.role_name == RoleName.MEMBER
        ):
            try:
                notify_events.notify_admins_event_coverage_upload(
                    db,
                    media=row,
                    request_id=request_id,
                    uploader=current_user,
                )
            except Exception:
                logging.getLogger(__name__).exception(
                    "Admin coverage upload notify failed for request %s media_id=%s",
                    request_id,
                    getattr(row, "id", None),
                )
        # Event photos: queue watermark derivative (never blocks successful upload).
        if not is_video:
            from app.services.event_photo_watermark import (
                mark_pending_for_event_photo,
                schedule_media_watermark,
            )

            try:
                row = mark_pending_for_event_photo(db, row)
                wm_media_id = row.id

                def _enqueue_watermark() -> None:
                    schedule_media_watermark(wm_media_id)

                background_tasks.add_task(_enqueue_watermark)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Failed to schedule watermark for media_id=%s", getattr(row, "id", None)
                )
        else:
            from app.models.watermark_constants import WATERMARK_SKIPPED

            try:
                row.watermark_status = WATERMARK_SKIPPED
                db.commit()
                db.refresh(row)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Failed to mark video watermark skipped media_id=%s",
                    getattr(row, "id", None),
                )
    if media_category == MEDIA_CATEGORY_EVALUATION and settings_crud.is_ai_media_evaluation_enabled(db):
        metadata_copy = evaluation_metadata
        media_id = row.id
        stash_evaluation_upload(media_id, content)

        def _enqueue_pipeline() -> None:
            schedule_deferred_media_evaluation(media_id, metadata_copy)

        background_tasks.add_task(_enqueue_pipeline)
    row = media_crud.get(db, row.id)
    return _media_out(row)  # type: ignore[arg-type]
