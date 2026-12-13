from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_admin, require_approved
from app.crud import member_notification_preference as pref_crud
from app.crud import notification as notification_crud
from app.crud import push_device_token as push_token_crud
from app.database import get_db
from app.models.enums import RoleName
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.member_api import (
    NotificationOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdate,
    PushTokenRegister,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


def _require_mobile_push_role(user: User) -> None:
    role_name = user.role.role_name if user.role else ""
    if role_name not in (RoleName.MEMBER, RoleName.ORGANIZATION):
        raise HTTPException(status_code=403, detail="Push tokens are for member and requestor apps only")


def _out(row) -> NotificationOut:
    return NotificationOut(
        id=row.id,
        title=row.title,
        message=row.message,
        is_read=row.is_read,
        category=getattr(row, "category", None) or "system_alert",
        priority=getattr(row, "priority", None) or "normal",
        action_type=getattr(row, "action_type", None),
        action_ref_id=getattr(row, "action_ref_id", None),
        created_at=row.created_at,
    )


def _announcement_notification_visible(db: Session, n, *, user_id: int) -> bool:
    """Hide announcement inbox rows after the member's 24h post-read window."""
    if (n.category or "").strip().lower() != "announcement":
        return True
    if (n.action_type or "").strip().lower() != "view_announcement":
        return True
    ref = n.action_ref_id
    if ref is None:
        return True
    from app.crud import announcement_member_read as read_crud

    return not read_crud.is_expired_for_user(
        db, announcement_id=int(ref), user_id=user_id
    )


@router.get("", response_model=list[NotificationOut])
def list_notifications(db: Session = Depends(get_db), current_user: User = Depends(require_approved)):
    rows = notification_crud.list_for_user(db, current_user.id)
    visible = [
        n for n in rows if _announcement_notification_visible(db, n, user_id=current_user.id)
    ]
    return [_out(n) for n in visible]


@router.post("/push-token", response_model=MessageResponse)
def register_push_token(
    body: PushTokenRegister,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    _require_mobile_push_role(current_user)
    platform = body.platform.strip().lower() or "android"
    push_token_crud.upsert(db, current_user.id, body.token, platform)
    return MessageResponse(message="Push token registered")


@router.delete("/push-token", response_model=MessageResponse)
def unregister_push_token(
    token: str = Query(..., min_length=10, max_length=512),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    _require_mobile_push_role(current_user)
    removed = push_token_crud.delete_token(db, current_user.id, token)
    return MessageResponse(message=f"Removed {removed} push token(s)")


@router.get("/preferences", response_model=NotificationPreferencesOut)
def get_notification_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    prefs = pref_crud.get_or_create(db, current_user.id)
    return NotificationPreferencesOut(**pref_crud.to_dict(prefs))


@router.patch("/preferences", response_model=NotificationPreferencesOut)
def update_notification_preferences(
    body: NotificationPreferencesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    prefs = pref_crud.update(
        db,
        current_user.id,
        evaluation_feedback=body.evaluation_feedback,
        event_calendar=body.event_calendar,
        system_announcements=body.system_announcements,
    )
    return NotificationPreferencesOut(**pref_crud.to_dict(prefs))


@router.patch("/{notification_id}/read", response_model=NotificationOut)
def mark_read(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_approved),
):
    row = notification_crud.get(db, notification_id, current_user.id)
    if not row:
        raise HTTPException(status_code=404, detail="Notification not found")
    return _out(notification_crud.mark_read(db, row))


@router.post("/read-all", response_model=MessageResponse)
def mark_all_read(db: Session = Depends(get_db), current_user: User = Depends(require_approved)):
    count = notification_crud.mark_all_read(db, current_user.id)
    return MessageResponse(message=f"Marked {count} notifications as read")


@router.delete("/read", response_model=MessageResponse)
def clear_read_notifications(db: Session = Depends(get_db), current_user: User = Depends(require_approved)):
    """Soft-clear read inbox rows for the current user (audit rows retained)."""
    count = notification_crud.dismiss_read_for_user(db, current_user.id)
    return MessageResponse(message=f"Cleared {count} read notifications")


@router.post("/cleanup-practice-spam", response_model=MessageResponse)
def cleanup_practice_eval_spam(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Remove legacy 'New media uploaded' and false-positive AI alerts from practice eval spam."""
    count = notification_crud.delete_practice_eval_spam(db, current_user.id)
    return MessageResponse(message=f"Removed {count} outdated practice-eval notifications")
