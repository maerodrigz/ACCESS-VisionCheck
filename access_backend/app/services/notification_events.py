"""Create notifications when platform events occur."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crud import member_notification_preference as member_pref_crud
from app.crud import notification as notification_crud
from app.crud import system_settings as settings_crud
from app.models.enums import RoleName, UserStatus
from app.models.media_constants import MEDIA_CATEGORY_EVENT
from app.models.role import Role
from app.models.user import User


def _admin_user_ids(db: Session) -> list[int]:
    return list(
        db.scalars(
            select(User.id)
            .join(Role, User.role_id == Role.id)
            .where(User.status == UserStatus.APPROVED, Role.role_name == RoleName.ADMIN)
        )
    )


def notify_user(
    db: Session,
    user_id: int,
    *,
    title: str,
    message: str,
    category: str = "system_alert",
    priority: str = "normal",
    action_type: str | None = None,
    action_ref_id: int | None = None,
) -> None:
    if not member_pref_crud.allows_category(db, user_id, category):
        return
    notification_crud.create(
        db,
        user_id,
        title,
        message,
        category=category,
        priority=priority,
        action_type=action_type,
        action_ref_id=action_ref_id,
    )


def notify_admins(
    db: Session,
    *,
    title: str,
    message: str,
    category: str = "system_alert",
    priority: str = "normal",
    action_type: str | None = None,
    action_ref_id: int | None = None,
) -> int:
    ids = _admin_user_ids(db)
    if not ids:
        return 0
    return notification_crud.broadcast(
        db,
        ids,
        title,
        message,
        category=category,
        priority=priority,
        action_type=action_type,
        action_ref_id=action_ref_id,
    )


def notify_documentation_request_submitted(db: Session, request_id: int, title: str, requester: str) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_request"):
        return
    actor = (requester or "").strip() or "A requestor"
    notify_admins(
        db,
        title=f"{actor} submitted a documentation request",
        message=f'"{title}" is waiting for review.',
        category="documentation_request",
        priority="high",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_documentation_request_resubmitted(
    db: Session,
    request_id: int,
    title: str,
    requester: str,
    *,
    event_date: str,
    previous_status: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_request"):
        return
    actor = (requester or "").strip() or "A requestor"
    notify_admins(
        db,
        title=f"{actor} resubmitted a documentation request",
        message=(
            f'"{title}" was rescheduled to {event_date} '
            f'(previously {previous_status}). Admin review is required.'
        ),
        category="documentation_request",
        priority="high",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_documentation_request_status(
    db: Session,
    user_id: int,
    request_id: int,
    title: str,
    status: str,
    rejection_reason: str | None = None,
) -> None:
    st = status.strip().lower()
    if st == "approved":
        if not settings_crud.is_notification_enabled(db, "notify_request_approved"):
            return
        msg = f'Your documentation request "{title}" was approved.'
        notif_title = "Request approved"
        priority = "high"
    elif st == "rejected":
        if not settings_crud.is_notification_enabled(db, "notify_request_rejected"):
            return
        reason = (rejection_reason or "").strip()
        if reason:
            msg = f'Your documentation request "{title}" was rejected. Reason: {reason}'
        else:
            msg = f'Your documentation request "{title}" was rejected. Contact the administrator for details.'
        notif_title = "Request rejected"
        priority = "high"
    elif st == "completed":
        if not settings_crud.is_notification_enabled(db, "notify_request_completed"):
            return
        msg = (
            f'Documentation for "{title}" has been completed. '
            "Open your request to review the gallery or leave feedback."
        )
        notif_title = "Documentation completed"
        priority = "normal"
    else:
        return
    notify_user(
        db,
        user_id,
        title=notif_title,
        message=msg,
        category="documentation_request",
        priority=priority,
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_task_assigned(db: Session, member_id: int, assignment_id: int, task_title: str, role: str) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_assignment"):
        return
    notify_user(
        db,
        member_id,
        title="New Documentation Assignment",
        message=(
            f'You have been assigned as {role.replace("_", " ").title()} for "{task_title}". '
            "Please accept or decline this assignment."
        ),
        category="task_assignment",
        priority="high",
        action_type="view_task",
        action_ref_id=assignment_id,
    )


def notify_assignment_accepted(
    db: Session,
    assignment_id: int,
    member_name: str,
    event_title: str,
    role: str,
    *,
    requestor_id: int | None = None,
    request_id: int | None = None,
) -> None:
    """No admin inbox ping; requestor is notified that coverage was confirmed."""
    if requestor_id is not None and request_id is not None:
        notify_requestor_coverage_accepted(
            db,
            requestor_id,
            request_id,
            event_title,
            member_name,
            role,
        )


def notify_assignment_declined(
    db: Session,
    assignment_id: int,
    member_name: str,
    event_title: str,
    role: str,
    reason: str,
    *,
    requestor_id: int | None = None,
    request_id: int | None = None,
) -> None:
    actor = (member_name or "").strip() or "A member"
    role_label = role.replace("_", " ").title()
    reason_text = (reason or "").strip()
    description = f'{role_label} assignment for "{event_title}".'
    if reason_text:
        description = f"{description} Reason: {reason_text}"
    notify_admins(
        db,
        title=f"{actor} declined an assignment",
        message=description,
        category="task_assignment",
        priority="high",
        action_type="view_task",
        action_ref_id=assignment_id,
    )
    if requestor_id is not None and request_id is not None:
        notify_requestor_coverage_declined(
            db,
            requestor_id,
            request_id,
            event_title,
            member_name,
            role,
            reason,
        )


def notify_assignment_completed(
    db: Session,
    assignment_id: int,
    member_id: int,
    member_name: str,
    event_title: str,
    role: str,
) -> None:
    actor = (member_name or "").strip() or "A member"
    role_label = role.replace("_", " ").title()
    notify_admins(
        db,
        title=f"{actor} completed an assignment",
        message=f'{role_label} assignment for "{event_title}".',
        category="task_assignment",
        priority="normal",
        action_type="view_task",
        action_ref_id=assignment_id,
    )
    notify_user(
        db,
        member_id,
        title="Assignment completed",
        message=f'You completed documentation for "{event_title}".',
        category="task_assignment",
        priority="normal",
        action_type="view_task",
        action_ref_id=assignment_id,
    )


def notify_requestor_request_submitted(
    db: Session,
    requestor_id: int,
    request_id: int,
    title: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_request"):
        return
    notify_user(
        db,
        requestor_id,
        title="Request submitted",
        message=(
            f'Your documentation request "{title}" was received and is pending admin review.'
        ),
        category="documentation_request",
        priority="normal",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_requestor_reschedule_pending(
    db: Session,
    requestor_id: int,
    request_id: int,
    title: str,
    event_date: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_request"):
        return
    notify_user(
        db,
        requestor_id,
        title="Schedule updated",
        message=(
            f'"{title}" was moved to {event_date} and is pending admin review again.'
        ),
        category="documentation_request",
        priority="high",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_requestor_coverage_assigned(
    db: Session,
    requestor_id: int,
    request_id: int,
    event_title: str,
    member_name: str,
    role: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_assignment"):
        return
    role_label = role.replace("_", " ").title()
    notify_user(
        db,
        requestor_id,
        title="Documentation team assigned",
        message=(
            f'{member_name} was assigned as {role_label} for "{event_title}". '
            "They must accept before coverage is confirmed."
        ),
        category="documentation_request",
        priority="normal",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_requestor_coverage_accepted(
    db: Session,
    requestor_id: int,
    request_id: int,
    event_title: str,
    member_name: str,
    role: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_assignment"):
        return
    actor = (member_name or "").strip() or "A member"
    role_label = role.replace("_", " ").title()
    notify_user(
        db,
        requestor_id,
        title=f"{actor} accepted an assignment",
        message=f'{role_label} assignment for "{event_title}".',
        category="documentation_request",
        priority="normal",
        action_type="view_request",
        action_ref_id=request_id,
    )


def notify_requestor_coverage_declined(
    db: Session,
    requestor_id: int,
    request_id: int,
    event_title: str,
    member_name: str,
    role: str,
    reason: str,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_assignment"):
        return
    actor = (member_name or "").strip() or "A member"
    role_label = role.replace("_", " ").title()
    preview = (reason or "").strip() or "No reason given"
    notify_user(
        db,
        requestor_id,
        title=f"{actor} declined an assignment",
        message=(
            f'{role_label} assignment for "{event_title}". '
            f"Reason: {preview}"
        ),
        category="documentation_request",
        priority="high",
        action_type="view_request",
        action_ref_id=request_id,
    )


GALLERY_BATCH_DEBOUNCE_MINUTES = 30
GALLERY_BATCH_THRESHOLD = 5


def gallery_batch_should_send(pending: int, minutes_since_last: float | None) -> bool:
    """Send a batched gallery ping when enough uploads queued or debounce window elapsed."""
    if pending <= 0:
        return False
    if pending >= GALLERY_BATCH_THRESHOLD:
        return True
    if minutes_since_last is not None and minutes_since_last >= GALLERY_BATCH_DEBOUNCE_MINUTES:
        return True
    return False


def notify_requestor_event_gallery_upload(
    db: Session,
    *,
    request_id: int,
) -> None:
    """Notify requestor when event gallery media is published (typically admin upload), not every file."""
    if not settings_crud.is_notification_enabled(db, "notify_request_gallery_uploads"):
        return

    from app.models.documentation_request import DocumentationRequest

    row = db.scalar(
        select(DocumentationRequest)
        .where(DocumentationRequest.id == request_id)
        .with_for_update()
    )
    if row is None:
        return

    status = (row.status or "").strip().lower()
    if status in ("completed", "rejected", "pending"):
        db.commit()
        return
    if status != "approved":
        db.commit()
        return

    event_title = row.title
    requestor_id = row.requestor_id
    now = datetime.now(timezone.utc)

    if not row.gallery_first_upload_notified:
        row.gallery_first_upload_notified = True
        row.gallery_upload_notify_pending = 0
        row.gallery_upload_last_notify_at = now
        db.commit()
        notify_user(
            db,
            requestor_id,
            title="Event gallery available",
            message=(
                f'Photos for "{event_title}" were added to your event gallery. '
                "Open gallery to view them."
            ),
            category="documentation_request",
            priority="normal",
            action_type="view_gallery",
            action_ref_id=request_id,
        )
        return

    row.gallery_upload_notify_pending = int(row.gallery_upload_notify_pending or 0) + 1
    last = row.gallery_upload_last_notify_at
    minutes_since: float | None = None
    if last is not None:
        minutes_since = (now - last).total_seconds() / 60.0

    pending = row.gallery_upload_notify_pending
    if not gallery_batch_should_send(pending, minutes_since):
        db.commit()
        return

    count_label = "photo" if pending == 1 else "photos"
    row.gallery_upload_notify_pending = 0
    row.gallery_upload_last_notify_at = now
    db.commit()
    notify_user(
        db,
        requestor_id,
        title="New gallery photos",
        message=f'{pending} more {count_label} were added to "{event_title}".',
        category="documentation_request",
        priority="normal",
        action_type="view_gallery",
        action_ref_id=request_id,
    )


def notify_event_member_assigned(
    db: Session,
    *,
    event_id: int,
    event_title: str,
    member_id: int,
    event_date: str | None = None,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_new_documentation_assignment"):
        return
    when = f" on {event_date}" if event_date else ""
    notify_user(
        db,
        member_id,
        title="Event assignment",
        message=f'You were assigned to "{event_title}"{when}.',
        category="task_assignment",
        priority="high",
        action_type="view_task",
        action_ref_id=event_id,
    )


COVERAGE_UPLOAD_CATEGORY = "media_evaluation"
COVERAGE_UPLOAD_ACTION = "view_gallery"


def _coverage_actor_name(uploader: User | None) -> str:
    if uploader is None:
        return "A member"
    return (getattr(uploader, "fullname", None) or getattr(uploader, "name", None) or "").strip() or "A member"


def _coverage_kind_from_file_type(file_type: str | None) -> str:
    return "video" if (file_type or "").strip().lower() == "video" else "photo"


def _coverage_kinds_from_message(message: str) -> set[str]:
    text = (message or "").lower()
    if "photos and videos" in text:
        return {"photo", "video"}
    kinds: set[str] = set()
    if "photos uploaded" in text or text.startswith("photos "):
        kinds.add("photo")
    if "videos uploaded" in text or text.startswith("videos "):
        kinds.add("video")
    return kinds


def _coverage_kind_label(kinds: set[str]) -> str:
    has_photo = "photo" in kinds
    has_video = "video" in kinds
    if has_photo and has_video:
        return "Photos and videos"
    if has_video:
        return "Videos"
    return "Photos"


def _coverage_upload_when(when: datetime | None) -> str:
    dt = when or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    tz_name = "Asia/Manila"
    try:
        from app.config import settings

        tz_name = (settings.evaluation_daily_timezone or "Asia/Manila").strip() or "Asia/Manila"
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Manila")
    local = dt.astimezone(tz)
    stamp = local.strftime("%d %b %Y, %I:%M %p").lstrip("0").replace(" 0", " ")
    return f"{stamp} PHT"


def coverage_upload_message(event_title: str, kinds: set[str], when: datetime | None) -> str:
    title = (event_title or "").strip() or "this event"
    return (
        f'New event coverage upload for "{title}". '
        f"{_coverage_kind_label(kinds)} uploaded on {_coverage_upload_when(when)}."
    )


def notify_admins_event_coverage_upload(
    db: Session,
    *,
    media,
    request_id: int | None,
    uploader: User | None,
) -> int:
    """Admin alert after a Member event-coverage file is saved. Coalesces a batch onto one unread row."""
    if media is None or getattr(media, "id", None) is None or request_id is None:
        return 0
    if (getattr(media, "media_category", None) or "") != MEDIA_CATEGORY_EVENT:
        return 0
    role_name = ""
    if uploader is not None and getattr(uploader, "role", None) is not None:
        role_name = uploader.role.role_name or ""
    if role_name != RoleName.MEMBER:
        return 0

    from app.models.documentation_request import DocumentationRequest

    req = db.get(DocumentationRequest, int(request_id))
    if req is None:
        return 0

    event_title = (req.title or "").strip() or "Event"
    actor = _coverage_actor_name(uploader)
    title = f"{actor} uploaded event coverage"
    kind = _coverage_kind_from_file_type(getattr(media, "file_type", None))
    uploaded_at = getattr(media, "uploaded_at", None)
    message = coverage_upload_message(event_title, {kind}, uploaded_at)

    sent = 0
    for admin_id in _admin_user_ids(db):
        if not member_pref_crud.allows_category(db, admin_id, COVERAGE_UPLOAD_CATEGORY):
            continue
        existing = notification_crud.find_unread_event_coverage_alert(
            db,
            admin_id,
            request_id=int(request_id),
            title=title,
        )
        if existing is not None:
            kinds = _coverage_kinds_from_message(existing.message)
            kinds.add(kind)
            notification_crud.update_message(
                db,
                existing,
                coverage_upload_message(event_title, kinds, uploaded_at),
            )
            sent += 1
            continue
        notification_crud.create(
            db,
            admin_id,
            title,
            message,
            category=COVERAGE_UPLOAD_CATEGORY,
            priority="normal",
            action_type=COVERAGE_UPLOAD_ACTION,
            action_ref_id=int(request_id),
        )
        sent += 1
    return sent


def notify_media_uploaded(db: Session, media_id: int, file_name: str, uploader: str) -> None:
    """Reserved for event-documentation uploads that need admin review — not member practice evals."""
    if not settings_crud.is_notification_enabled(db, "notify_system_alerts"):
        return
    actor = (uploader or "").strip() or "A member"
    notify_admins(
        db,
        title=f"{actor} uploaded event documentation",
        message=f'File "{file_name}" is ready for review.',
        category="media_evaluation",
        priority="normal",
        action_type="review_media",
        action_ref_id=media_id,
    )


def notify_media_evaluated(db: Session, user_id: int, media_id: int, file_name: str, score_pct: int) -> None:
    """Optional score ping — disabled for routine practice evals (see media_pipeline)."""
    if not settings_crud.is_notification_enabled(db, "notify_evaluation_completed"):
        return
    notify_user(
        db,
        user_id,
        title="Media evaluation completed",
        message=f'Your upload "{file_name}" scored {score_pct}%.',
        category="media_evaluation",
        priority="normal",
        action_type="view_result",
        action_ref_id=media_id,
    )


def classify_integrity_review_alert(
    ai_info: dict | None,
    *,
    detection_label: str = "",
    file_name: str = "",
    uploader: str = "",
) -> tuple[str, str, str, str]:
    """Map visual risk + provenance policy to admin alert title/priority/copy.

    Returns (title, priority, admin_message, member_message).
    Never claims AI-generated solely from missing provenance.
    """
    info = ai_info if isinstance(ai_info, dict) else {}
    risk = str(info.get("visual_risk_level") or info.get("risk_level") or "").strip().lower()
    outcome = str(info.get("provenance_policy_outcome") or "").strip().lower()
    driver = str(info.get("primary_review_driver") or "").strip().lower()
    label = (detection_label or str(info.get("verdict") or "")).strip().lower()
    name = (file_name or "upload").strip() or "upload"
    who = (uploader or "Member").strip() or "Member"

    provenance_hold = outcome in (
        "source_unverified",
        "source_partially_verified",
    ) or driver.startswith("provenance_") or driver in (
        "filename_reexport",
        "provenance_download_resave",
        "provenance_absent",
        "provenance_partial_android",
        "provenance_partial_other",
    )

    high_ai = risk == "high" or label in ("ai_generated", "ai") or driver == "visual_high"
    # B before A when explicitly suspicious
    if risk == "suspicious" or label == "suspicious" or driver == "visual_suspicious":
        return (
            "Suspicious Media: Review Required",
            "high",
            (
                f'Suspicious indicators found on "{name}" by {who}. '
                "This is not a confirmed AI determination. Review recommended."
            ),
            (
                f'Your upload "{name}" flagged suspicious indicators and needs admin review. '
                "This is not a final AI decision."
            ),
        )

    # A. High visual AI risk
    if high_ai:
        return (
            "AI Risk Alert",
            "high",
            (
                f'High AI-generation risk detected on "{name}" by {who}. '
                "Administrator review required."
            ),
            f'Your upload "{name}" shows high AI-generation risk and needs admin review.',
        )

    # C. Low AI risk with absent/partial provenance
    if (risk in ("", "low") or label in ("human", "authentic", "")) and provenance_hold:
        return (
            "Source Verification Required",
            "normal",
            (
                f'Camera capture provenance could not be confirmed for "{name}" by {who}. '
                "Administrator verification required."
            ),
            (
                f'Your upload "{name}" needs administrator verification of capture source. '
                "This is not treated as AI-generated content."
            ),
        )

    # D. Other review-required cases
    if driver == "detector_unavailable":
        reason = "Automated authenticity analysis was incomplete."
    elif driver == "security_ai_metadata":
        reason = "AI-related metadata indicators require verification."
    elif driver == "combined":
        reason = "Multiple integrity signals require administrator verification."
    elif outcome in ("elevated_ai_risk", "high_ai_risk"):
        reason = "Elevated integrity signals require administrator verification."
    else:
        reason = "Administrator verification is required before release."

    return (
        "Media Pending Verification",
        "normal",
        f'{reason} File "{name}" uploaded by {who}.',
        f'Your upload "{name}" is pending administrator verification.',
    )


def notify_ai_detection_alert(
    db: Session,
    media_id: int,
    file_name: str,
    uploader: str,
    *,
    member_id: int | None = None,
    detection_label: str = "ai_generated",
    ai_info: dict | None = None,
) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_system_alerts"):
        return
    title, priority, admin_msg, member_msg = classify_integrity_review_alert(
        ai_info,
        detection_label=detection_label,
        file_name=file_name,
        uploader=uploader,
    )
    # One row per admin + media; skip if an integrity review alert already exists.
    ids = _admin_user_ids(db)
    for admin_id in ids:
        if not member_pref_crud.allows_category(db, admin_id, "ai_detection"):
            continue
        notification_crud.create_media_integrity_alert_once(
            db,
            admin_id,
            title=title,
            message=admin_msg,
            priority=priority,
            media_id=media_id,
        )
    if member_id:
        notify_user(
            db,
            member_id,
            title="Media pending verification"
            if title != "AI Risk Alert" and "Suspicious" not in title
            else "Media under review",
            message=member_msg,
            category="ai_detection",
            priority="normal",
            action_type="view_result",
            action_ref_id=media_id,
        )


def notify_member_admin_feedback(
    db: Session,
    member_id: int,
    *,
    remarks: str,
) -> None:
    """Alert a member about rankings competency / performance remarks (not a media eval row)."""
    if not settings_crud.is_notification_enabled(db, "notify_evaluation_completed"):
        return
    preview = (remarks or "").strip()
    if not preview:
        return
    if len(preview) > 180:
        preview = f"{preview[:177]}…"
    notify_user(
        db,
        member_id,
        title="Feedback from administrator",
        message=preview,
        category="media_evaluation",
        priority="normal",
        action_type="view_admin_feedback",
        # Member id for audit; mobile opens rankings/profile feedback, not MED-* eval report.
        action_ref_id=member_id,
    )


def notify_feedback_submitted(db: Session, feedback_id: int, event_title: str, rating: int, from_user: str) -> None:
    if not settings_crud.is_notification_enabled(db, "notify_system_alerts"):
        return
    notify_admins(
        db,
        title="New feedback submitted",
        message=f'{from_user} rated "{event_title}" {rating}/5.',
        category="feedback",
        priority="normal",
        action_type="view_feedback",
        action_ref_id=feedback_id,
    )
