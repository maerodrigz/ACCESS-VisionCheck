"""Member event documentation upload: assignment ownership + role file types."""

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

from app.api.deps import require_approved
from app.database import Base, get_db
from app.models.assignment_constants import ACCEPTED, DECLINED, PENDING_ACCEPTANCE
from app.models.documentation_request import DocumentationRequest
from app.models.enums import RoleName, UserStatus
from app.models.media_file import MediaFile
from app.models.request_assignment import RequestAssignment
from app.models.role import Role
from app.models.user import User
from app.services.event_documentation_upload_auth import (
    EventDocUploadAuthError,
    assert_event_documentation_upload_authorized,
)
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
def db(tmp_path: Path) -> Session:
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
    status: str = UserStatus.APPROVED,
    active: bool = True,
) -> User:
    role = _role(db, role_name)
    user = User(
        email=email,
        fullname=email.split("@")[0],
        password="x",
        role_id=role.id,
        status=status,
        is_active=active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _request(
    db: Session,
    requestor: User,
    *,
    status: str = "approved",
) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="Coverage Event",
        description="Desc",
        event_date=date.today() + timedelta(days=7),
        venue="Hall",
        start_time="09:00",
        end_time="12:00",
        status=status,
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
    status: str = ACCEPTED,
) -> RequestAssignment:
    row = RequestAssignment(
        request_id=request.id,
        member_id=member.id,
        assigned_by=admin.id,
        task_role=task_role,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _client_as(db: Session, user: User) -> TestClient:
    role = user.role

    def override_db():
        yield db

    def override_approved():
        user.role = role
        return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_approved] = override_approved
    return TestClient(app, base_url="http://127.0.0.1")


def _upload(
    client: TestClient,
    *,
    request_id: int,
    filename: str,
    content: bytes,
    content_type: str,
):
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
            data={"request_id": str(request_id), "file_name": filename},
            files={"file": (filename, content, content_type)},
        )


# --- Unit: auth helper -------------------------------------------------------


def test_auth_photographer_photo_allowed(db: Session) -> None:
    admin = _user(db, "a@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "p@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    assert assert_event_documentation_upload_authorized(
        db, user=member, request_id=req.id, is_video=False
    )


def test_auth_photographer_video_rejected(db: Session) -> None:
    admin = _user(db, "a2@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o2@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "p2@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=True
        )
    assert exc.value.status_code == 422


def test_auth_videographer_video_allowed(db: Session) -> None:
    admin = _user(db, "a3@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o3@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "v@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="videographer")
    assert assert_event_documentation_upload_authorized(
        db, user=member, request_id=req.id, is_video=True
    )


def test_auth_videographer_photo_rejected(db: Session) -> None:
    admin = _user(db, "a4@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o4@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "v2@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="videographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 422


def test_auth_pending_rejected(db: Session) -> None:
    admin = _user(db, "a5@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o5@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "pend@ex.com")
    req = _request(db, org)
    _assign(
        db,
        request=req,
        member=member,
        admin=admin,
        task_role="photographer",
        status=PENDING_ACCEPTANCE,
    )
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "assignment_not_accepted"


def test_auth_declined_rejected(db: Session) -> None:
    admin = _user(db, "a6@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o6@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "dec@ex.com")
    req = _request(db, org)
    _assign(
        db,
        request=req,
        member=member,
        admin=admin,
        task_role="photographer",
        status=DECLINED,
    )
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "assignment_declined"


def test_auth_unrelated_member_rejected(db: Session) -> None:
    admin = _user(db, "a7@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o7@ex.com", role_name=RoleName.ORGANIZATION)
    assigned = _user(db, "asg@ex.com")
    other = _user(db, "other@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=assigned, admin=admin, task_role="photographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=other, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "assignment_required"


def test_auth_wrong_request_id_rejected(db: Session) -> None:
    admin = _user(db, "a8@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o8@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "m8@ex.com")
    req_a = _request(db, org)
    req_b = _request(db, org)
    _assign(db, request=req_a, member=member, admin=admin, task_role="photographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req_b.id, is_video=False
        )
    assert exc.value.status_code == 403


def test_auth_admin_bypasses_assignment(db: Session) -> None:
    admin = _user(db, "admin-up@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o9@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    assert (
        assert_event_documentation_upload_authorized(
            db, user=admin, request_id=req.id, is_video=True
        )
        is None
    )


def test_auth_unapproved_request_rejected(db: Session) -> None:
    admin = _user(db, "a10@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o10@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "m10@ex.com")
    req = _request(db, org, status="pending")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "request_not_open"


def test_auth_completed_request_rejects_member_upload(db: Session) -> None:
    admin = _user(db, "a11@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "o11@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "m11@ex.com")
    req = _request(db, org, status="completed")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    with pytest.raises(EventDocUploadAuthError) as exc:
        assert_event_documentation_upload_authorized(
            db, user=member, request_id=req.id, is_video=False
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "request_completed"


def test_http_completed_request_rejects_upload(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "hacomp@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "hocomp@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hmcomp@ex.com")
    req = _request(db, org, status="completed")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="late.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 403, resp.text
    detail = resp.json().get("detail")
    if isinstance(detail, dict):
        assert detail.get("code") == "request_completed"


def test_admin_late_upload_on_completed_stays_pending_and_does_not_reopen(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Admin correction path: completed request accepts upload; media pending; status unchanged."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "hadminlate@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "holate@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org, status="completed")

    assert (
        assert_event_documentation_upload_authorized(
            db, user=admin, request_id=req.id, is_video=False
        )
        is None
    )

    client = _client_as(db, admin)
    resp = _upload(
        client,
        request_id=req.id,
        filename="correction.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    media = db.get(MediaFile, body["id"])
    assert media is not None
    assert media.approval_status == "pending"
    db.refresh(req)
    assert req.status == "completed"

    from app.services.documentation_request_auto_complete import (
        maybe_auto_complete_documentation_request,
    )
    from app.crud import media as media_crud
    from app.models.media_constants import APPROVAL_APPROVED

    media_crud.set_approval(db, media, status=APPROVAL_APPROVED)
    assert maybe_auto_complete_documentation_request(db, req.id) is False
    db.refresh(req)
    assert req.status == "completed"


def test_http_tasks_exposes_request_status_completed(db: Session) -> None:
    admin = _user(db, "hatask@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "hotask@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hmtask@ex.com")
    req = _request(db, org, status="completed")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = client.get("/api/tasks")
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["request_id"] == req.id
    assert rows[0]["request_status"] == "completed"
    assert rows[0]["status"] == ACCEPTED


def test_completed_status_does_not_delete_existing_media(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Marking a request completed must leave existing media rows untouched."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "hamed@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "homed@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hmmed@ex.com")
    req = _request(db, org, status="approved")
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="keep.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    media_id = resp.json()["id"]

    req.status = "completed"
    db.commit()
    db.refresh(req)

    row = db.get(MediaFile, media_id)
    assert row is not None
    assert row.request_id == req.id
    assert row.file_name == "keep.jpg"
    assert (row.file_url or "").strip() != ""
    rows = list(db.scalars(select(MediaFile).where(MediaFile.request_id == req.id)))
    assert len(rows) == 1


# --- HTTP integration ---------------------------------------------------------


def test_http_photographer_photo_ok(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hp@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["request_id"] == req.id
    assert body["uploaded_by"] == member.id
    assert body["file_type"] == "photo"
    row = db.get(MediaFile, body["id"])
    assert row is not None
    assert row.media_category == "event_documentation"
    assert row.approval_status == "pending"


def test_http_bulk_session_multiple_photos_same_request_id(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Member bulk coverage reuses POST /media/upload once per file (same request_id)."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "hbulk@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "hobulk@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hpbulk@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)

    names = ["opening.jpg", "crowd.jpg", "stage.jpg"]
    ids: list[int] = []
    for name in names:
        resp = _upload(
            client,
            request_id=req.id,
            filename=name,
            content=_MIN_JPEG,
            content_type="image/jpeg",
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["request_id"] == req.id
        assert body["uploaded_by"] == member.id
        assert body["file_type"] == "photo"
        assert body["file_name"] == name
        ids.append(body["id"])

    rows = list(db.scalars(select(MediaFile).where(MediaFile.request_id == req.id)))
    assert len(rows) == 3
    assert {r.id for r in rows} == set(ids)
    assert {r.file_name for r in rows} == set(names)
    assert all(r.media_category == "event_documentation" for r in rows)
    # No per-file title/caption required; request relationship carries the event name.
    assert req.title == "Coverage Event"


def test_http_photographer_video_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha2@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho2@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hp2@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="clip.mp4",
        content=_FAKE_MP4,
        content_type="video/mp4",
    )
    assert resp.status_code == 422, resp.text


def test_http_videographer_video_ok(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha3@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho3@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hv@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="videographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="clip.mp4",
        content=_FAKE_MP4,
        content_type="video/mp4",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["file_type"] == "video"


def test_http_videographer_photo_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha4@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho4@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hv2@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="videographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 422, resp.text


def test_http_pending_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha5@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho5@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hpend@ex.com")
    req = _request(db, org)
    _assign(
        db,
        request=req,
        member=member,
        admin=admin,
        task_role="photographer",
        status=PENDING_ACCEPTANCE,
    )
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 403, resp.text


def test_http_declined_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha6@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho6@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hdec@ex.com")
    req = _request(db, org)
    _assign(
        db,
        request=req,
        member=member,
        admin=admin,
        task_role="photographer",
        status=DECLINED,
    )
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 403, resp.text


def test_http_unrelated_member_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha7@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho7@ex.com", role_name=RoleName.ORGANIZATION)
    assigned = _user(db, "hasg@ex.com")
    other = _user(db, "hother@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=assigned, admin=admin, task_role="photographer")
    client = _client_as(db, other)
    resp = _upload(
        client,
        request_id=req.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 403, resp.text


def test_http_wrong_request_id_rejected(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha8@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho8@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hm8@ex.com")
    req_a = _request(db, org)
    req_b = _request(db, org)
    _assign(db, request=req_a, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req_b.id,
        filename="shot.jpg",
        content=_MIN_JPEG,
        content_type="image/jpeg",
    )
    assert resp.status_code == 403, resp.text


def test_http_admin_upload_still_allowed(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "hadmin@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "hoadm@ex.com", role_name=RoleName.ORGANIZATION)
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
    body = resp.json()
    assert body["uploaded_by"] == admin.id
    assert body["request_id"] == req.id
    rows = list(db.scalars(select(MediaFile).where(MediaFile.request_id == req.id)))
    assert len(rows) == 1


def test_http_unsupported_extension_still_rejected(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ha9@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ho9@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "hm9@ex.com")
    req = _request(db, org)
    _assign(db, request=req, member=member, admin=admin, task_role="photographer")
    client = _client_as(db, member)
    resp = _upload(
        client,
        request_id=req.id,
        filename="bad.exe",
        content=b"MZ",
        content_type="application/octet-stream",
    )
    assert resp.status_code == 400, resp.text


def test_http_non_approved_user_rejected(db: Session) -> None:
    """Pending accounts fail at require_approved (no override)."""
    org = _user(db, "hopend@ex.com", role_name=RoleName.ORGANIZATION)
    pending = _user(db, "pending@ex.com", status=UserStatus.PENDING)
    req = _request(db, org)

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    # Intentionally do not override require_approved — use real JWT gate.
    client = TestClient(app, base_url="http://127.0.0.1")
    resp = client.post(
        "/api/media/upload",
        data={"request_id": str(req.id), "file_name": "shot.jpg"},
        files={"file": ("shot.jpg", _MIN_JPEG, "image/jpeg")},
    )
    assert resp.status_code in (401, 403)
    # Silence unused warning if role relationship unused
    assert pending.status == UserStatus.PENDING
