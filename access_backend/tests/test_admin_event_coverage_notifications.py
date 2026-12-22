"""Admin notifications for Member event coverage uploads."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.api.deps import require_admin, require_approved
from app.crud import notification as notification_crud
from app.database import Base, get_db
from app.models.assignment_constants import ACCEPTED
from app.models.documentation_request import DocumentationRequest
from app.models.enums import RoleName, UserStatus
from app.models.media_file import MediaFile
from app.models.notification import Notification
from app.models.request_assignment import RequestAssignment
from app.models.role import Role
from app.models.user import User
from app.services import notification_events as notify_events
from main import app

_MIN_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
    b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
    b"\x1c $.\' \",#\x1c\x1c(7),01444\x1f\'9=82<.342\xff\xc0\x00\x0b\x08"
    b"\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\xff\xc4\x00\x14\x10\x01\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00\x08"
    b"\x01\x01\x00\x00?\x00\xaa\xff\xd9"
)
_FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


@pytest.fixture()
def db(tmp_path: Path, monkeypatch) -> Session:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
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
        app.dependency_overrides.clear()


def _role(db: Session, name: str) -> Role:
    existing = db.scalar(select(Role).where(Role.role_name == name))
    if existing is not None:
        return existing
    role = Role(role_name=name)
    db.add(role)
    db.flush()
    return role


def _user(
    db: Session,
    email: str,
    *,
    role_name: str = RoleName.MEMBER,
    fullname: str | None = None,
) -> User:
    role = _role(db, role_name)
    user = User(
        email=email,
        fullname=fullname or email.split("@")[0],
        password="x",
        role_id=role.id,
        status=UserStatus.APPROVED,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    user.role = role
    return user


def _request(db: Session, requestor: User, *, title: str = "Campus Fair") -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title=title,
        description="Desc",
        event_date=date.today() + timedelta(days=7),
        venue="Hall",
        start_time="09:00",
        end_time="12:00",
        status="approved",
        requirements="Coverage needed: Photo and Video",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _assign(
    db: Session,
    *,
    request: DocumentationRequest,
    member: User,
    admin: User,
    task_role: str,
) -> RequestAssignment:
    row = RequestAssignment(
        request_id=request.id,
        member_id=member.id,
        assigned_by=admin.id,
        task_role=task_role,
        status=ACCEPTED,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _client_as(db: Session, user: User, *, admin: bool = False) -> TestClient:
    role = user.role

    def override_db():
        yield db

    def override_approved():
        user.role = role
        return user

    def override_admin():
        user.role = role
        return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_approved] = override_approved
    if admin:
        app.dependency_overrides[require_admin] = override_admin
    return TestClient(app, base_url="http://127.0.0.1")


def _upload(
    client: TestClient,
    *,
    request_id: int | None,
    filename: str,
    content: bytes,
    content_type: str,
):
    data = {"file_name": filename}
    if request_id is not None:
        data["request_id"] = str(request_id)
    with (
        patch(
            "app.services.supabase_storage.is_supabase_storage_configured",
            return_value=False,
        ),
        patch(
            "app.services.firebase_storage.is_firebase_storage_configured",
            return_value=False,
        ),
        patch(
            "app.services.notification_events.notify_requestor_event_gallery_upload",
        ),
        patch("app.services.fcm_push.send_to_user_async", lambda *a, **k: None),
    ):
        return client.post(
            "/api/media/upload",
            data=data,
            files={"file": (filename, content, content_type)},
        )


def _coverage_rows(db: Session, admin_id: int) -> list[Notification]:
    return [
        row
        for row in notification_crud.list_for_admin_inbox(db, admin_user_id=admin_id)
        if (row.action_type or "") == "view_gallery"
        and "uploaded event coverage" in (row.title or "")
    ]


def test_successful_member_coverage_upload_creates_admin_notification(db: Session) -> None:
    admin = _user(db, "admin-cov@ex.com", role_name=RoleName.ADMIN, fullname="Admin User")
    org = _user(db, "org-cov@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "maria@ex.com", fullname="Maria Santos")
    req = _request(db, org, title="Campus Fair")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")

    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="opening.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    media = db.get(MediaFile, resp.json()["id"])
    assert media is not None
    assert media.request_id == req.id

    rows = _coverage_rows(db, admin.id)
    assert len(rows) == 1
    note = rows[0]
    assert note.title == "Maria Santos uploaded event coverage"
    assert "Maria Santos" in note.title
    assert "Campus Fair" in note.message
    assert "New event coverage upload" in note.message
    assert "Photos" in note.message
    assert "uploaded on" in note.message
    assert note.action_ref_id == req.id
    assert note.is_read is False
    db.refresh(req)
    assert req.status == "approved"


def test_failed_and_rejected_uploads_do_not_notify(db: Session) -> None:
    admin = _user(db, "admin-fail@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "org-fail@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "photo-fail@ex.com", fullname="Photo Fail")
    outsider = _user(db, "outsider@ex.com", fullname="Outsider")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")

    member_client = _client_as(db, member)
    bad_type = _upload(
        member_client,
        request_id=req.id,
        filename="clip.mp4",
        content=_FAKE_MP4,
        content_type="video/mp4",
    )
    assert bad_type.status_code == 422, bad_type.text

    outsider_client = _client_as(db, outsider)
    denied = _upload(
        outsider_client,
        request_id=req.id,
        filename="nope.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert denied.status_code == 403, denied.text

    assert _coverage_rows(db, admin.id) == []
    db.refresh(req)
    assert req.status == "approved"


def test_batch_and_duplicate_callbacks_do_not_duplicate_notifications(db: Session) -> None:
    admin = _user(db, "admin-batch@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "org-batch@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "both@ex.com", fullname="Juan Dela Cruz")
    req = _request(db, org, title="Sports Fest")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")

    client = _client_as(db, member)
    first = _upload(
        client,
        request_id=req.id,
        filename="one.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    second = _upload(
        client,
        request_id=req.id,
        filename="two.jpg",
        content=_MIN_JPEG + b"2",
        content_type="image/jpeg",
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    media = db.get(MediaFile, first.json()["id"])
    assert media is not None
    notify_events.notify_admins_event_coverage_upload(
        db, media=media, request_id=req.id, uploader=member
    )

    video = MediaFile(
        uploaded_by=member.id,
        request_id=req.id,
        file_name="clip.mp4",
        file_type="video",
        file_url="/uploads/videos/clip.mp4",
        media_category="event_documentation",
        approval_status="pending",
    )
    db.add(video)
    db.commit()
    db.refresh(video)
    notify_events.notify_admins_event_coverage_upload(
        db, media=video, request_id=req.id, uploader=member
    )
    notify_events.notify_admins_event_coverage_upload(
        db, media=video, request_id=req.id, uploader=member
    )

    rows = _coverage_rows(db, admin.id)
    assert len(rows) == 1
    assert rows[0].title == "Juan Dela Cruz uploaded event coverage"
    assert "Sports Fest" in rows[0].message
    assert "Photos and videos" in rows[0].message
    assert rows[0].action_ref_id == req.id


def test_notification_read_unread_keeps_the_row(db: Session) -> None:
    admin = _user(db, "admin-read@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "org-read@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "reader@ex.com", fullname="Ana Cruz")
    req = _request(db, org, title="Open House")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")

    member_client = _client_as(db, member)
    resp = _upload(
        member_client,
        request_id=req.id,
        filename="hall.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    rows = _coverage_rows(db, admin.id)
    assert len(rows) == 1
    note_id = rows[0].id
    assert rows[0].is_read is False

    admin_client = _client_as(db, admin, admin=True)
    marked = admin_client.patch(f"/api/admin/notifications/{note_id}/read")
    assert marked.status_code == 200, marked.text
    assert marked.json()["is_read"] is True

    inbox = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    kept = next(n for n in inbox if n.id == note_id)
    assert kept.is_read is True
    stored = db.get(Notification, note_id)
    assert stored is not None
    assert stored.dismissed_at is None


def test_upload_does_not_complete_documentation_and_mark_complete_still_works(
    db: Session,
) -> None:
    admin = _user(db, "admin-done@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "org-done@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "done@ex.com", fullname="Dan Thee")
    req = _request(db, org, title="Seminar Day")
    req.event_date = date.today() - timedelta(days=1)
    req.requirements = "Coverage needed: Photo"
    db.commit()
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")

    member_client = _client_as(db, member)
    resp = _upload(
        member_client,
        request_id=req.id,
        filename="stage.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    db.refresh(req)
    assert req.status == "approved"
    assert len(_coverage_rows(db, admin.id)) == 1

    media = db.get(MediaFile, resp.json()["id"])
    assert media is not None
    from app.crud import media as media_crud
    from app.models.media_constants import APPROVAL_APPROVED

    media_crud.set_approval(db, media, status=APPROVAL_APPROVED)
    db.refresh(req)
    assert req.status == "approved"

    admin_client = _client_as(db, admin, admin=True)
    completed = admin_client.patch(
        f"/api/service-requests/{req.id}", json={"status": "Completed"}
    )
    assert completed.status_code == 200, completed.text
    db.refresh(req)
    assert req.status == "completed"


def test_admin_gallery_upload_does_not_create_member_coverage_alert(db: Session) -> None:
    admin = _user(db, "admin-self@ex.com", role_name=RoleName.ADMIN, fullname="Admin Self")
    org = _user(db, "org-self@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    client = _client_as(db, admin)
    resp = _upload(
        client,
        request_id=req.id,
        filename="admin.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    assert _coverage_rows(db, admin.id) == []


def test_existing_event_documentation_title_still_visible(db: Session, monkeypatch) -> None:
    monkeypatch.setattr("app.services.fcm_push.send_to_user_async", lambda *a, **k: None)
    admin = _user(db, "admin-legacy@ex.com", role_name=RoleName.ADMIN)
    notify_events.notify_media_uploaded(
        db, media_id=22, file_name="opening.jpg", uploader="Juan Dela Cruz"
    )
    inbox = notification_crud.list_for_admin_inbox(db, admin_user_id=admin.id)
    titles = {n.title for n in inbox}
    assert "Juan Dela Cruz uploaded event documentation" in titles
    legacy = next(n for n in inbox if n.title.endswith("uploaded event documentation"))
    assert legacy.action_type == "review_media"
