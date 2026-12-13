"""Admin inbox: mark-all-read, soft-clear read, actor-first titles."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.crud import notification as notification_crud
from app.database import Base
from app.models.enums import RoleName, UserStatus
from app.models.notification import Notification
from app.models.role import Role
from app.models.user import User
from app.services import notification_events as notify_events


@pytest.fixture()
def db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _role(db: Session, name: str) -> Role:
    existing = db.scalar(select(Role).where(Role.role_name == name))
    if existing is not None:
        return existing
    role = Role(role_name=name)
    db.add(role)
    db.flush()
    return role


def _user(db: Session, email: str, *, role_name: str = RoleName.ADMIN) -> User:
    role = _role(db, role_name)
    user = User(
        email=email,
        fullname=email.split("@")[0],
        password="x",
        role_id=role.id,
        status=UserStatus.APPROVED,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_mark_all_read_only_affects_unread_visible(db: Session, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.fcm_push.send_to_user_async",
        lambda *a, **k: None,
    )
    admin = _user(db, "admin-read@ex.com")
    notification_crud.create(
        db, admin.id, "Shan Lee declined an assignment", "Photographer assignment.",
        category="task_assignment", action_type="view_task", action_ref_id=1,
    )
    notification_crud.create(
        db, admin.id, "Other alert", "body",
        category="documentation_request", action_type="view_request", action_ref_id=2,
    )
    unread = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    assert len(unread) == 2
    assert all(not n.is_read for n in unread)

    count = notification_crud.mark_all_read_admin_inbox(db, admin_user_id=admin.id)
    assert count == 2
    after = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    assert len(after) == 2
    assert all(n.is_read for n in after)


def test_clear_read_soft_dismisses_and_keeps_unread(db: Session, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.fcm_push.send_to_user_async",
        lambda *a, **k: None,
    )
    admin = _user(db, "admin-clear@ex.com")
    read_row = notification_crud.create(
        db,
        admin.id,
        "Dan Thee declined an assignment",
        'Photographer assignment for "A".',
        category="task_assignment",
        action_type="view_task",
        action_ref_id=3,
    )
    unread_row = notification_crud.create(
        db,
        admin.id,
        "Maria Santos uploaded event documentation",
        'File "x.jpg" is ready for review.',
        category="media_evaluation",
        action_type="review_media",
        action_ref_id=9,
    )
    notification_crud.mark_read(db, read_row)

    cleared = notification_crud.dismiss_read_admin_inbox(db, admin_user_id=admin.id)
    assert cleared == 1

    inbox = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    assert len(inbox) == 1
    assert inbox[0].id == unread_row.id
    assert inbox[0].is_read is False

    # Audit row retained
    stored = db.get(Notification, read_row.id)
    assert stored is not None
    assert stored.dismissed_at is not None
    assert stored.is_read is True


def test_actor_first_titles_from_notification_events(db: Session, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.fcm_push.send_to_user_async",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "app.crud.system_settings.is_notification_enabled",
        lambda *a, **k: True,
    )
    admin = _user(db, "admin-titles@ex.com")
    _user(db, "member@ex.com", role_name=RoleName.MEMBER)

    notify_events.notify_assignment_declined(
        db,
        assignment_id=11,
        member_name="Shan Lee",
        event_title="Non-faculty Seminar",
        role="photographer",
        reason="Unavailable",
    )
    notify_events.notify_media_uploaded(
        db, media_id=22, file_name="opening.jpg", uploader="Juan Dela Cruz"
    )

    inbox = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    titles = {n.title for n in inbox}
    assert "Shan Lee declined an assignment" in titles
    assert "Juan Dela Cruz uploaded event documentation" in titles
    declined = next(n for n in inbox if "declined" in n.title)
    assert declined.message.startswith("Photographer assignment")
    assert "Shan Lee" not in declined.message


def test_generic_title_when_actor_blank(db: Session, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.fcm_push.send_to_user_async",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "app.crud.system_settings.is_notification_enabled",
        lambda *a, **k: True,
    )
    admin = _user(db, "admin-generic@ex.com")
    notify_events.notify_assignment_declined(
        db,
        assignment_id=12,
        member_name="   ",
        event_title="Event",
        role="videographer",
        reason="x",
    )
    inbox = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    assert any(n.title.startswith("A member declined an assignment") for n in inbox)
