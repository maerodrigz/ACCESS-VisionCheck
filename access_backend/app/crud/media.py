"""media_files CRUD."""

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, or_, select

from app.config import settings
from app.services.evaluation_daily import evaluation_calendar_date
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models.ai_review_history import AiReviewHistory
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    FB_FAILED,
    FB_NOT_PUBLISHED,
    FB_PUBLISHED,
    FB_PUBLISHING,
    MEDIA_CATEGORY_EVALUATION,
    MEDIA_CATEGORY_EVENT,
)
from app.models.archive import Archive
from app.models.media_file import MediaFile
from app.services.media_file_hash import MEMBER_EVAL_FILE_HASH_INDEX


class EvaluationDuplicateUploadError(Exception):
    """Same member re-uploaded identical evaluation bytes (SHA-256 match)."""


def member_evaluation_hash_exists(db: Session, *, user_id: int, file_hash: str) -> bool:
    """True if this member already submitted these exact bytes for evaluation (includes archived)."""
    if not file_hash:
        return False
    count = db.scalar(
        select(func.count())
        .select_from(MediaFile)
        .where(
            MediaFile.uploaded_by == user_id,
            MediaFile.media_category == MEDIA_CATEGORY_EVALUATION,
            MediaFile.file_hash == file_hash,
        )
    )
    return int(count or 0) > 0


def assert_member_evaluation_not_duplicate(
    db: Session, *, user_id: int, file_hash: str
) -> None:
    if member_evaluation_hash_exists(db, user_id=user_id, file_hash=file_hash):
        raise EvaluationDuplicateUploadError()


def _is_member_eval_file_hash_conflict(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    if orig is not None:
        pgcode = getattr(orig, "pgcode", None)
        if pgcode == "23505":
            diag = getattr(orig, "diag", None)
            name = getattr(diag, "constraint_name", None) if diag else None
            if name == MEMBER_EVAL_FILE_HASH_INDEX:
                return True
    text = str(exc).lower()
    return MEMBER_EVAL_FILE_HASH_INDEX.lower() in text


def discard_stored_upload_blob(stored_url: str | None) -> None:
    """Remove bytes after a failed DB insert (e.g. concurrent duplicate race)."""
    if stored_url and stored_url.strip():
        _delete_media_file_from_disk(stored_url)


def count_member_evaluations_today(db: Session, user_id: int) -> int:
    """Practice evaluation uploads on the current calendar day (EVALUATION_DAILY_TIMEZONE)."""
    today = evaluation_calendar_date()
    tz_name = (settings.evaluation_daily_timezone or "UTC").strip()
    local_upload_day = func.date(func.timezone(tz_name, MediaFile.uploaded_at))
    return (
        db.scalar(
            select(func.count())
            .select_from(MediaFile)
            .where(
                MediaFile.uploaded_by == user_id,
                MediaFile.media_category == MEDIA_CATEGORY_EVALUATION,
                local_upload_day == today,
            )
        )
        or 0
    )


def list_media(
    db: Session,
    *,
    uploaded_by: int | None = None,
    file_type: str | None = None,
    search: str | None = None,
    request_id: int | None = None,
    media_category: str | None = None,
    approval_status: str | None = None,
    facebook_publish_status: str | None = None,
    exclude_archived: bool = True,
    include_storage_removed: bool = True,
) -> list[MediaFile]:
    q = select(MediaFile).options(
        joinedload(MediaFile.evaluations),
        joinedload(MediaFile.ai_detection_results),
        joinedload(MediaFile.uploader),
        joinedload(MediaFile.request),
    )
    if uploaded_by is not None:
        q = q.where(MediaFile.uploaded_by == uploaded_by)
    if file_type:
        q = q.where(MediaFile.file_type == file_type)
    if request_id is not None:
        q = q.where(MediaFile.request_id == request_id)
    if media_category:
        q = q.where(MediaFile.media_category == media_category)
    if approval_status:
        q = q.where(MediaFile.approval_status == approval_status)
    if facebook_publish_status:
        q = q.where(MediaFile.facebook_publish_status == facebook_publish_status)
    if search:
        term = f"%{search.strip()}%"
        q = q.where(or_(MediaFile.file_name.ilike(term), MediaFile.file_type.ilike(term)))
    if exclude_archived:
        archived_ids = select(Archive.media_id)
        q = q.where(~MediaFile.id.in_(archived_ids))
    if not include_storage_removed:
        q = q.where(MediaFile.storage_removed_at.is_(None))
    q = q.order_by(MediaFile.uploaded_at.desc())
    return list(db.scalars(q).unique())


def list_event_documentation_media(
    db: Session,
    *,
    approval_status: str | None = None,
    facebook_publish_status: str | None = None,
    request_id: int | None = None,
    search: str | None = None,
    exclude_archived: bool = True,
) -> list[MediaFile]:
    """Event gallery admin list — uploader + request only (no evaluation/AI joins)."""
    q = select(MediaFile).options(
        joinedload(MediaFile.uploader),
        joinedload(MediaFile.request),
    )
    q = q.where(MediaFile.media_category == MEDIA_CATEGORY_EVENT)
    if request_id is not None:
        q = q.where(MediaFile.request_id == request_id)
    if approval_status:
        q = q.where(MediaFile.approval_status == approval_status)
    if facebook_publish_status:
        q = q.where(MediaFile.facebook_publish_status == facebook_publish_status)
    if search:
        term = f"%{search.strip()}%"
        q = q.where(or_(MediaFile.file_name.ilike(term), MediaFile.file_type.ilike(term)))
    if exclude_archived:
        archived_ids = select(Archive.media_id)
        q = q.where(~MediaFile.id.in_(archived_ids))
    q = q.order_by(MediaFile.uploaded_at.desc())
    return list(db.scalars(q).unique())


def list_approved_event_gallery(
    db: Session,
    *,
    file_type: str | None = None,
    search: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[MediaFile]:
    """Event documentation media for member and requestor galleries.

    Includes approved and completed requests. Completed events are where
    admins usually upload the finished photos and videos.
    """
    q = (
        select(MediaFile)
        .options(
            joinedload(MediaFile.uploader),
            joinedload(MediaFile.request),
        )
        .join(DocumentationRequest, MediaFile.request_id == DocumentationRequest.id)
        .where(MediaFile.media_category == MEDIA_CATEGORY_EVENT)
        .where(MediaFile.approval_status != APPROVAL_REJECTED)
        .where(MediaFile.request_id.isnot(None))
        .where(func.lower(DocumentationRequest.status).in_(("approved", "completed")))
        .where(MediaFile.storage_removed_at.is_(None))
    )
    if file_type:
        q = q.where(MediaFile.file_type == file_type)
    if search:
        term = f"%{search.strip()}%"
        q = q.where(
            or_(
                MediaFile.file_name.ilike(term),
                DocumentationRequest.title.ilike(term),
            )
        )
    q = q.order_by(MediaFile.uploaded_at.desc())
    if limit is not None:
        q = q.limit(limit).offset(offset)
    return list(db.scalars(q).unique())


def gallery_media_json(m: MediaFile, base_url: str | None = None) -> dict:
    """Member gallery payload — excludes evaluation scores and AI metadata.

    Response ``file_url`` is the preferred display URL (watermarked when ready).
    The database column ``media_files.file_url`` remains the original upload.
    """
    from app.services.event_photo_watermark import display_media_file_url
    from app.services.supabase_storage import normalize_supabase_storage_url

    req = m.request
    if req is None or m.request_id is None:
        raise ValueError("Gallery media must be linked to a documentation request")
    url = normalize_supabase_storage_url(display_media_file_url(m))
    if base_url and url.startswith("/"):
        url = f"{base_url}{url}"
    return {
        "id": m.id,
        "request_id": m.request_id,
        "file_name": m.file_name,
        "file_type": m.file_type,
        "file_url": url,
        "uploaded_at": m.uploaded_at,
        "event_title": req.title,
        "event_date": req.event_date,
        "event_description": (req.description or "").strip() or None,
        "facebook_publish_status": m.facebook_publish_status,
        "facebook_post_id": m.facebook_post_id
        if m.facebook_publish_status == "published"
        else None,
        "watermark_status": getattr(m, "watermark_status", None),
    }


def get(db: Session, media_id: int) -> MediaFile | None:
    return db.scalar(
        select(MediaFile)
        .options(
            joinedload(MediaFile.evaluations),
            joinedload(MediaFile.ai_detection_results),
            joinedload(MediaFile.comments),
            joinedload(MediaFile.request),
        )
        .where(MediaFile.id == media_id)
    )


def count_for_uploader(db: Session, user_id: int) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(MediaFile)
            .where(MediaFile.uploaded_by == user_id)
        )
        or 0
    )


def _delete_media_ids(db: Session, media_ids: list[int]) -> tuple[int, int]:
    deleted = 0
    failed = 0
    for media_id in media_ids:
        media = get(db, media_id)
        if not media:
            continue
        try:
            delete_media(db, media)
            deleted += 1
        except RuntimeError:
            failed += 1
    return deleted, failed


def delete_all_for_uploader(db: Session, user_id: int) -> tuple[int, int]:
    """Delete every media_files row for [user_id]. Returns (deleted, failed)."""
    media_ids = list(
        db.scalars(
            select(MediaFile.id)
            .where(MediaFile.uploaded_by == user_id)
            .order_by(MediaFile.id)
        )
    )
    return _delete_media_ids(db, media_ids)


def delete_practice_evaluations_for_uploader(db: Session, user_id: int) -> tuple[int, int]:
    """Remove practice evaluation uploads for a member (clears Media Integrity queue)."""
    media_ids = list(
        db.scalars(
            select(MediaFile.id)
            .where(
                MediaFile.uploaded_by == user_id,
                MediaFile.media_category == MEDIA_CATEGORY_EVALUATION,
            )
            .order_by(MediaFile.id)
        )
    )
    return _delete_media_ids(db, media_ids)


def delete_orphan_practice_evaluations(db: Session) -> tuple[int, int]:
    """Delete practice eval media with no uploader (left after account permanent delete)."""
    media_ids = list(
        db.scalars(
            select(MediaFile.id)
            .where(
                MediaFile.media_category == MEDIA_CATEGORY_EVALUATION,
                MediaFile.uploaded_by.is_(None),
            )
            .order_by(MediaFile.id)
        )
    )
    return _delete_media_ids(db, media_ids)


def _delete_media_file_from_disk(file_url: str | None) -> None:
    from app.services.storage_deletion import StorageDeleteOutcome, delete_storage_for_file_url

    result = delete_storage_for_file_url(file_url)
    if result.outcome == StorageDeleteOutcome.FAILED:
        raise RuntimeError(result.error or "Storage delete failed")


# Placeholder when the member frees cloud storage but keeps the evaluation row.
REMOVED_STORAGE_FILE_URL = "/uploads/__storage_removed__"


def is_storage_cleanup_pending(media: object) -> bool:
    """True while the gallery flag is set and the original object URL is still stored."""
    if getattr(media, "storage_removed_at", None) is None:
        return False
    url = (getattr(media, "file_url", None) or "").strip()
    return url != REMOVED_STORAGE_FILE_URL


def remove_practice_storage_only(db: Session, media: MediaFile) -> MediaFile:
    """Hide a practice upload from the active gallery and delete its blob.

    The media row, evaluations, scores, AI results, and XP stay. The gallery
    flag is committed before the blob delete so a failed cloud call cannot
    bring the file back. A later call retries the blob delete when the
    original URL is still stored.
    """
    if media.media_category != MEDIA_CATEGORY_EVALUATION:
        raise ValueError("Only practice evaluation uploads can use remove storage.")
    if not media.evaluations:
        raise ValueError("Wait until evaluation finishes before removing the file.")

    fully_removed = (
        media.storage_removed_at is not None
        and (media.file_url or "") == REMOVED_STORAGE_FILE_URL
    )
    if fully_removed:
        raise ValueError("File storage was already removed for this submission.")

    old_url = media.file_url
    if media.storage_removed_at is None:
        media.storage_removed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(media)

    if old_url and old_url != REMOVED_STORAGE_FILE_URL:
        _delete_media_file_from_disk(old_url)

    if (media.file_url or "") != REMOVED_STORAGE_FILE_URL:
        media.file_url = REMOVED_STORAGE_FILE_URL
        db.commit()
        db.refresh(media)
    return media


def _integrity_block_reason(exc: IntegrityError) -> str:
    """Short, non-sensitive reason for admin/logs (constraint name or SQLSTATE class)."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None) if orig is not None else None
    constraint = getattr(diag, "constraint_name", None) if diag is not None else None
    if constraint:
        return f"database constraint {constraint}"
    msg = str(orig or exc)
    if "ai_review_history" in msg and "ai_detection_id" in msg:
        return "ai_review_history.ai_detection_id not-null during cascade"
    if "submission_chains" in msg and "root_media_id" in msg:
        return "submission_chains.root_media_id restrict"
    return "linked database records"


def delete_media_row_only(db: Session, media: MediaFile, *, commit: bool = True) -> None:
    """Delete DB row only (evaluations/AI cascade). Caller must have removed storage already.

    When [commit] is False, uses a savepoint so a failed delete does not roll back
    earlier work in the caller's transaction (e.g. submission-chain cleanup).

    Explicitly removes ai_review_history for this media first so ORM delete-orphan of
    ai_detection_results cannot null a NOT NULL ai_detection_id.
    """

    def _delete_row() -> None:
        db.execute(delete(AiReviewHistory).where(AiReviewHistory.media_id == media.id))
        db.flush()
        db.delete(media)
        db.flush()

    try:
        if commit:
            _delete_row()
            db.commit()
        else:
            with db.begin_nested():
                _delete_row()
    except IntegrityError as exc:
        if commit:
            db.rollback()
        reason = _integrity_block_reason(exc)
        raise RuntimeError(
            "This file is linked to other records and could not be deleted "
            f"({reason}). Try archiving it instead, or remove related evaluations first."
        ) from exc


def delete_media(db: Session, media: MediaFile) -> None:
    if media.file_url and media.file_url != REMOVED_STORAGE_FILE_URL:
        _delete_media_file_from_disk(media.file_url)
    wm = getattr(media, "watermarked_file_url", None)
    if wm and wm.strip() and wm != REMOVED_STORAGE_FILE_URL:
        try:
            _delete_media_file_from_disk(wm)
        except Exception:
            # Still remove the DB row; storage retry is best-effort for derivatives.
            pass
    delete_media_row_only(db, media, commit=True)


def create(db: Session, data: dict) -> MediaFile:
    row = MediaFile(**data)
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_member_eval_file_hash_conflict(exc):
            raise EvaluationDuplicateUploadError() from exc
        raise
    db.refresh(row)
    return get(db, row.id)  # type: ignore[arg-type]


def set_approval(
    db: Session,
    media: MediaFile,
    *,
    status: str,
    rejection_reason: str | None = None,
) -> MediaFile:
    media.approval_status = status
    media.approval_rejection_reason = rejection_reason if status == APPROVAL_REJECTED else None
    db.commit()
    db.refresh(media)
    return media


def set_facebook_publish_status(
    db: Session,
    media: MediaFile,
    *,
    status: str,
    facebook_post_id: str | None = None,
    error: str | None = None,
) -> MediaFile:
    media.facebook_publish_status = status
    if status == FB_PUBLISHING:
        pass
    elif status == FB_PUBLISHED:
        media.facebook_post_id = facebook_post_id
        media.facebook_published_at = datetime.now(timezone.utc)
        media.is_best_shot = False
    elif status == FB_FAILED:
        if error:
            media.approval_rejection_reason = media.approval_rejection_reason  # no-op preserve
    elif status == FB_NOT_PUBLISHED:
        media.facebook_post_id = None
        media.facebook_published_at = None
    db.commit()
    db.refresh(media)
    return media


def set_curation(
    db: Session,
    media: MediaFile,
    *,
    is_best_shot: bool | None = None,
    album_name_override: str | None = None,
    update_album: bool = False,
) -> MediaFile:
    if is_best_shot is not None:
        if media.facebook_publish_status == FB_PUBLISHED and is_best_shot:
            raise ValueError("Published media cannot be marked as a best pick.")
        media.is_best_shot = is_best_shot
    if update_album:
        media.album_name_override = (album_name_override or "").strip() or None
    db.commit()
    db.refresh(media)
    return media


def is_event_documentation_publishable(media: MediaFile) -> bool:
    """Facebook publish requires admin-approved event documentation (best-shot)."""
    return (
        media.media_category == MEDIA_CATEGORY_EVENT
        and media.approval_status == APPROVAL_APPROVED
        and media.is_best_shot
        and media.facebook_publish_status in (FB_NOT_PUBLISHED, FB_FAILED)
    )
