from datetime import datetime, timezone

from sqlalchemy import and_, delete, not_, or_, select, update
from sqlalchemy.orm import Session, joinedload

from app.crud import member_notification_preference as member_pref_crud
from app.models.ai_detection_result import AiDetectionResult
from app.models.enums import RoleName, UserStatus
from app.models.notification import Notification
from app.models.role import Role
from app.models.user import User


def _visible_inbox_clause():
    """Inbox rows that have not been soft-cleared (dismissed)."""
    return Notification.dismissed_at.is_(None)


def list_for_user(db: Session, user_id: int, *, limit: int = 100) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == user_id, _visible_inbox_clause())
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
    )


def get(db: Session, notification_id: int, user_id: int) -> Notification | None:
    return db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
    )


def get_by_id(db: Session, notification_id: int) -> Notification | None:
    return db.get(Notification, notification_id)


def mark_read(db: Session, notification: Notification) -> Notification:
    notification.is_read = True
    db.commit()
    db.refresh(notification)
    return notification


def mark_all_read(db: Session, user_id: int) -> int:
    result = db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.is_read.is_(False),
            Notification.dismissed_at.is_(None),
        )
        .values(is_read=True)
    )
    db.commit()
    return result.rowcount


def mark_all_read_all(db: Session) -> int:
    result = db.execute(
        update(Notification).where(Notification.is_read.is_(False)).values(is_read=True)
    )
    db.commit()
    return result.rowcount


def _admin_user_ids_subquery():
    return select(User.id).join(Role, User.role_id == Role.id).where(
        User.status == UserStatus.APPROVED,
        Role.role_name == RoleName.ADMIN,
    )


def _admin_inbox_visibility_clause():
    """Admin-facing alerts: requestor workflow, integrity review, event doc uploads, assignment exceptions.

    Title matching keeps historical generic titles and actor-first titles.
    """
    member_only_actions = ("milestone", "view_admin_feedback", "view_result")
    assignment_titles = or_(
        Notification.title.in_(("Assignment declined", "Assignment completed")),
        Notification.title.like("% declined an assignment"),
        Notification.title.like("% completed an assignment"),
        Notification.title.like("% accepted an assignment"),
    )
    media_upload_titles = or_(
        Notification.title == "New media uploaded",
        Notification.title.like("% uploaded event documentation"),
    )
    coverage_upload_titles = Notification.title.like("% uploaded event coverage")
    return and_(
        or_(Notification.action_type.is_(None), Notification.action_type.notin_(member_only_actions)),
        or_(
            Notification.category.in_(("documentation_request", "feedback", "ai_detection")),
            and_(
                Notification.category == "media_evaluation",
                media_upload_titles,
                Notification.action_type.in_(("review_media", "view_result")),
            ),
            and_(
                Notification.category == "media_evaluation",
                coverage_upload_titles,
                Notification.action_type == "view_gallery",
            ),
            and_(
                Notification.category == "task_assignment",
                assignment_titles,
            ),
        ),
    )


def purge_admin_inbox_noise(db: Session) -> int:
    """Remove admin rows that are member milestones, assignment echoes, or legacy practice-eval spam."""
    result = db.execute(
        delete(Notification).where(
            Notification.user_id.in_(_admin_user_ids_subquery()),
            not_(_admin_inbox_visibility_clause()),
        )
    )
    db.commit()
    return result.rowcount or 0


def mark_all_read_admin_inbox(db: Session, *, admin_user_id: int | None = None) -> int:
    clauses = [
        Notification.is_read.is_(False),
        Notification.dismissed_at.is_(None),
        _admin_inbox_visibility_clause(),
    ]
    if admin_user_id is not None:
        clauses.append(Notification.user_id == int(admin_user_id))
    else:
        clauses.append(Notification.user_id.in_(_admin_user_ids_subquery()))
    result = db.execute(update(Notification).where(*clauses).values(is_read=True))
    db.commit()
    return result.rowcount


def dismiss_read_for_user(db: Session, user_id: int) -> int:
    """Soft-clear read notifications from the inbox (rows retained for audit)."""
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.is_read.is_(True),
            Notification.dismissed_at.is_(None),
        )
        .values(dismissed_at=now)
    )
    db.commit()
    return result.rowcount or 0


def delete_read_for_user(db: Session, user_id: int) -> int:
    """Backward-compatible alias: soft-dismiss read inbox rows (no hard delete)."""
    return dismiss_read_for_user(db, user_id)


def delete_all_read(db: Session) -> int:
    """Soft-dismiss all read notifications (audit rows retained)."""
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(Notification)
        .where(Notification.is_read.is_(True), Notification.dismissed_at.is_(None))
        .values(dismissed_at=now)
    )
    db.commit()
    return result.rowcount or 0


def dismiss_read_admin_inbox(db: Session, *, admin_user_id: int | None = None) -> int:
    """Soft-clear read admin-inbox alerts for one admin (or all admins)."""
    now = datetime.now(timezone.utc)
    clauses = [
        Notification.is_read.is_(True),
        Notification.dismissed_at.is_(None),
        _admin_inbox_visibility_clause(),
    ]
    if admin_user_id is not None:
        clauses.append(Notification.user_id == int(admin_user_id))
    else:
        clauses.append(Notification.user_id.in_(_admin_user_ids_subquery()))
    result = db.execute(update(Notification).where(*clauses).values(dismissed_at=now))
    db.commit()
    return result.rowcount or 0


def delete_read_admin_inbox(db: Session, *, admin_user_id: int | None = None) -> int:
    """Backward-compatible alias: soft-dismiss read admin inbox rows."""
    return dismiss_read_admin_inbox(db, admin_user_id=admin_user_id)


def delete_practice_eval_spam(db: Session, user_id: int) -> int:
    """Remove legacy admin alerts from the old every-eval notification behavior."""
    flagged_media_ids = select(AiDetectionResult.media_id).where(
        AiDetectionResult.detection_result.in_(("suspicious", "ai_generated"))
    )

    removed = 0
    for clause in (
        delete(Notification).where(
            Notification.user_id == user_id,
            Notification.category == "media_evaluation",
            Notification.title == "New media uploaded",
        ),
        delete(Notification).where(
            Notification.user_id == user_id,
            Notification.category == "media_evaluation",
            Notification.title == "Media evaluation completed",
        ),
        delete(Notification).where(
            Notification.user_id == user_id,
            Notification.category == "ai_detection",
            Notification.title == "AI detection alert",
            Notification.action_ref_id.notin_(flagged_media_ids),
        ),
    ):
        result = db.execute(clause)
        removed += result.rowcount or 0
    db.commit()
    return removed


def create(
    db: Session,
    user_id: int,
    title: str,
    message: str,
    *,
    category: str = "system_alert",
    priority: str = "normal",
    action_type: str | None = None,
    action_ref_id: int | None = None,
) -> Notification:
    row = Notification(
        user_id=user_id,
        title=title,
        message=message,
        category=category,
        priority=priority,
        action_type=action_type,
        action_ref_id=action_ref_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    from app.services.fcm_push import send_to_user_async

    send_to_user_async(
        user_id,
        title,
        message,
        category=category,
        notification_id=row.id,
        action_type=action_type,
        action_ref_id=action_ref_id,
    )
    return row


def find_media_integrity_alert(
    db: Session,
    user_id: int,
    media_id: int,
) -> Notification | None:
    """Existing integrity review alert for this admin + media (any read state)."""
    return db.scalar(
        select(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.category == "ai_detection",
            Notification.action_type == "review_media",
            Notification.action_ref_id == media_id,
        )
        .order_by(Notification.created_at.desc())
        .limit(1)
    )


def find_unread_event_coverage_alert(
    db: Session,
    user_id: int,
    *,
    request_id: int,
    title: str,
) -> Notification | None:
    """Unread coverage-upload alert for this admin, event, and member title."""
    return db.scalar(
        select(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.is_read.is_(False),
            Notification.dismissed_at.is_(None),
            Notification.category == "media_evaluation",
            Notification.action_type == "view_gallery",
            Notification.action_ref_id == request_id,
            Notification.title == title,
        )
        .order_by(Notification.created_at.desc())
        .limit(1)
    )


def update_message(db: Session, notification: Notification, message: str) -> Notification:
    """Refresh stored copy without creating a new row or sending another push."""
    notification.message = message
    db.commit()
    db.refresh(notification)
    return notification


def create_media_integrity_alert_once(
    db: Session,
    user_id: int,
    *,
    title: str,
    message: str,
    priority: str,
    media_id: int,
) -> Notification | None:
    """Idempotent admin integrity alert: at most one row per admin + media_id."""
    existing = find_media_integrity_alert(db, user_id, media_id)
    if existing is not None:
        return existing
    return create(
        db,
        user_id,
        title,
        message,
        category="ai_detection",
        priority=priority,
        action_type="review_media",
        action_ref_id=media_id,
    )


def mark_media_integrity_alerts_resolved(db: Session, media_id: int) -> int:
    """Mark outstanding admin integrity alerts for a media as read (resolved). History kept."""
    if media_id is None or int(media_id) <= 0:
        return 0
    result = db.execute(
        update(Notification)
        .where(
            Notification.category == "ai_detection",
            Notification.action_type == "review_media",
            Notification.action_ref_id == int(media_id),
            Notification.is_read.is_(False),
            Notification.user_id.in_(_admin_user_ids_subquery()),
        )
        .values(is_read=True)
    )
    db.commit()
    return result.rowcount or 0


def list_all(db: Session, limit: int = 100) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification)
            .options(joinedload(Notification.user))
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
    )


def list_for_admin_inbox(
    db: Session,
    limit: int = 200,
    *,
    admin_user_id: int | None = None,
) -> list[Notification]:
    """Notifications for one Admin account (not other admins' copies, not member inboxes)."""
    purge_admin_inbox_noise(db)
    clauses = [_admin_inbox_visibility_clause(), _visible_inbox_clause()]
    if admin_user_id is not None:
        clauses.append(Notification.user_id == int(admin_user_id))
    else:
        clauses.append(Notification.user_id.in_(_admin_user_ids_subquery()))
    return list(
        db.scalars(
            select(Notification)
            .options(joinedload(Notification.user))
            .where(*clauses)
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
    )


def broadcast(
    db: Session,
    user_ids: list[int],
    title: str,
    message: str,
    *,
    category: str = "system_alert",
    priority: str = "normal",
    action_type: str | None = None,
    action_ref_id: int | None = None,
) -> int:
    sent = 0
    for uid in user_ids:
        if not member_pref_crud.allows_category(db, uid, category):
            continue
        create(
            db,
            uid,
            title,
            message,
            category=category,
            priority=priority,
            action_type=action_type,
            action_ref_id=action_ref_id,
        )
        sent += 1
    return sent


def notification_to_dict(n: Notification) -> dict:
    return {
        "id": n.id,
        "user_id": n.user_id,
        "title": n.title,
        "message": n.message,
        "is_read": n.is_read,
        "category": n.category,
        "priority": n.priority,
        "action_type": n.action_type,
        "action_ref_id": n.action_ref_id,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }
