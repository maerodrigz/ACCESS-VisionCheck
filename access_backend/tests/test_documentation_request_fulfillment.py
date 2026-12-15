"""Documentation request fulfillment parser + Mark completed gates (isolated DB)."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 — register metadata

from app.database import Base, get_db
from app.models.archive import Archive
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_NOT_APPLICABLE,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    MEDIA_CATEGORY_EVENT,
    MEDIA_CATEGORY_EVALUATION,
)
from app.models.media_file import MediaFile
from app.models.request_assignment import RequestAssignment
from app.models.role import Role
from app.models.user import User
from app.models.assignment_constants import ACCEPTED
from app.services.documentation_request_fulfillment import (
    assert_can_mark_completed,
    evaluate_fulfillment,
    parse_required_coverage,
)
from main import app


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
        app.dependency_overrides.clear()


def _role(db: Session, name: str) -> Role:
    role = Role(role_name=name)
    db.add(role)
    db.flush()
    return role


def _user(db: Session, email: str, *, role_name: str = "Organization") -> User:
    role = _role(db, role_name)
    user = User(
        email=email,
        fullname=email.split("@")[0],
        password="x",
        role_id=role.id,
        status="approved",
        is_active=True,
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
    requirements: str | None = "Coverage needed: Photo",
    event_date: date | None = None,
) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="Fulfillment Test Event",
        description="Desc",
        event_date=event_date or (date.today() + timedelta(days=21)),
        venue="Hall A",
        start_time="09:00",
        end_time="11:00",
        requirements=requirements,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _media(
    db: Session,
    *,
    request_id: int,
    uploader_id: int,
    file_type: str = "photo",
    approval_status: str = APPROVAL_PENDING,
    media_category: str = MEDIA_CATEGORY_EVENT,
    file_name: str = "shot.jpg",
) -> MediaFile:
    row = MediaFile(
        uploaded_by=uploader_id,
        request_id=request_id,
        file_name=file_name,
        file_type=file_type,
        file_url=f"/uploads/{file_name}",
        media_category=media_category,
        approval_status=approval_status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --- Parser -----------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Coverage needed: Photo", frozenset({"photo"})),
        ("Coverage needed: Video", frozenset({"video"})),
        ("Coverage needed: Photo and Video", frozenset({"photo", "video"})),
        ("coverage needed: PHOTO", frozenset({"photo"})),
        ("COVERAGE NEEDED: video", frozenset({"video"})),
        ("Coverage needed: Photos", frozenset({"photo"})),
        ("Coverage needed: Videos", frozenset({"video"})),
        ("  Coverage needed: Photo and Video  \nSpecial instructions: bring lights", frozenset({"photo", "video"})),
        ("Coverage needed: Photo\nSpecial instructions: Video preferred as backup", frozenset({"photo"})),
        ("Special instructions: Photo and Video", None),
        ("", None),
        (None, None),
        ("Please document the event", None),
        ("Coverage needed:", None),
    ],
)
def test_parse_required_coverage(text, expected) -> None:
    assert parse_required_coverage(text) == expected


def test_evaluate_fallback_requires_any_eligible_media(db: Session) -> None:
    org = _user(db, "fallback-org@example.com")
    req = _request(db, org, requirements=None)
    summary = evaluate_fulfillment(db, req)
    assert summary.fallback_any is True
    assert summary.complete is False
    assert "at least one eligible" in (summary.message or "").lower()

    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_type="photo",
        approval_status=APPROVAL_APPROVED,
    )
    summary2 = evaluate_fulfillment(db, req)
    assert summary2.complete is True
    assert summary2.eligible_count == 1


def test_evaluate_legacy_not_applicable_does_not_count(db: Session) -> None:
    """Existing not_applicable rows are preserved but do not fulfill requirements."""
    org = _user(db, "na-org@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_type="photo",
        approval_status=APPROVAL_NOT_APPLICABLE,
    )
    summary = evaluate_fulfillment(db, req)
    assert summary.complete is False
    assert summary.eligible_count == 0


def test_evaluate_photo_and_video_missing_video(db: Session) -> None:
    org = _user(db, "pv-org@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo and Video")
    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_type="photo",
        approval_status=APPROVAL_APPROVED,
    )
    summary = evaluate_fulfillment(db, req)
    assert summary.complete is False
    assert summary.missing_types == ("video",)
    assert "video" in (summary.message or "").lower()


def test_evaluate_ignores_archived_rejected_pending_and_practice(db: Session) -> None:
    org = _user(db, "ignore-org@example.com")
    admin = _user(db, "ignore-admin@example.com", role_name="Admin")
    req = _request(db, org, requirements="Coverage needed: Photo")

    archived = _media(db, request_id=req.id, uploader_id=org.id, file_name="arch.jpg")
    db.add(Archive(media_id=archived.id, archived_by=admin.id))
    db.commit()

    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_name="rej.jpg",
        approval_status=APPROVAL_REJECTED,
    )
    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_name="pend.jpg",
        approval_status=APPROVAL_PENDING,
    )
    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_name="practice.jpg",
        media_category=MEDIA_CATEGORY_EVALUATION,
        approval_status=APPROVAL_NOT_APPLICABLE,
    )

    summary = evaluate_fulfillment(db, req)
    assert summary.complete is False
    assert summary.eligible_count == 0

    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        file_name="ok.jpg",
        approval_status=APPROVAL_APPROVED,
    )
    summary2 = evaluate_fulfillment(db, req)
    assert summary2.complete is True
    assert summary2.eligible_count == 1


def test_assert_requires_approved_status(db: Session) -> None:
    org = _user(db, "status-org@example.com")
    req = _request(db, org, status="pending", requirements="Coverage needed: Photo")
    _media(db, request_id=req.id, uploader_id=org.id)
    with pytest.raises(ValueError, match="approved"):
        assert_can_mark_completed(db, req)


# --- HTTP PATCH completed ---------------------------------------------------


def _admin_client(db: Session) -> tuple[TestClient, User]:
    admin_role = _role(db, "Admin")
    admin = User(
        email="fulfill-admin@example.com",
        fullname="Admin",
        password="x",
        role_id=admin_role.id,
        status="approved",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)

    admin.role = admin_role

    def override_db():
        yield db

    def override_admin():
        return admin

    from app.api.deps import require_admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_admin] = override_admin
    return TestClient(app, base_url="http://127.0.0.1"), admin


def test_patch_completed_manual_disallowed_even_when_fulfilled(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "ok-org@example.com")
    req = _request(
        db,
        org,
        requirements="Coverage needed: Photo",
        event_date=date.today() + timedelta(days=40),
    )
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    detail = str(resp.json().get("detail", "")).lower()
    assert "manual completion" in detail
    db.refresh(req)
    assert req.status == "approved"


def test_patch_completed_photo_video_missing_video(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "miss-v@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo and Video")
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        file_type="photo",
        approval_status=APPROVAL_APPROVED,
    )

    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    detail = str(resp.json().get("detail", "")).lower()
    assert "manual completion" in detail
    db.refresh(req)
    assert req.status == "approved"


def test_patch_completed_no_media(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "none@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    assert "manual completion" in str(resp.json().get("detail", "")).lower()
    db.refresh(req)
    assert req.status == "approved"


def test_patch_completed_only_archived(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "arch@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    media = _media(db, request_id=req.id, uploader_id=admin.id)
    db.add(Archive(media_id=media.id, archived_by=admin.id))
    db.commit()

    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400


def test_patch_completed_only_rejected(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "rej@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_REJECTED,
    )
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400


def test_patch_completed_only_pending(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "pend@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_PENDING,
    )
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400


def test_patch_completed_assignment_without_media_fails(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "assign-org@example.com")
    member = _user(db, "assign-member@example.com", role_name="Member")
    req = _request(db, org, requirements="Coverage needed: Photo")
    db.add(
        RequestAssignment(
            request_id=req.id,
            member_id=member.id,
            assigned_by=admin.id,
            task_role="photographer",
            status=ACCEPTED,
        )
    )
    db.commit()

    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400


def test_patch_completed_media_without_assignment_still_disallowed(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "no-assign@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    assert "manual completion" in str(resp.json().get("detail", "")).lower()
    db.refresh(req)
    assert req.status == "approved"


def test_upload_does_not_auto_complete(db: Session) -> None:
    org = _user(db, "upload-org@example.com")
    req = _request(db, org, status="approved", requirements="Coverage needed: Photo")
    _media(db, request_id=req.id, uploader_id=org.id)
    db.refresh(req)
    assert req.status == "approved"


def test_patch_completed_requires_admin(db: Session) -> None:
    org = _user(db, "member-org@example.com")
    req = _request(db, org, requirements="Coverage needed: Photo")
    _media(db, request_id=req.id, uploader_id=org.id)

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    # No require_admin override — real auth should reject missing/invalid token.
    client = TestClient(app, base_url="http://127.0.0.1")
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code in (401, 403)


def test_get_service_request_includes_fulfillment(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "get-org@example.com")
    req = _request(db, org, requirements="Coverage needed: Video")
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        file_type="video",
        approval_status=APPROVAL_APPROVED,
    )

    from app.api.deps import require_approved

    def override_approved():
        return admin

    app.dependency_overrides[require_approved] = override_approved
    resp = client.get(f"/api/service-requests/{req.id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fulfillment"]["complete"] is True
    assert "video" in body["fulfillment"]["required_types"]


def test_auto_complete_on_media_approval_idempotent(db: Session) -> None:
    from app.crud import media as media_crud
    from app.services.documentation_request_auto_complete import (
        maybe_auto_complete_documentation_request,
    )

    org = _user(db, "auto-org@example.com")
    admin = _user(db, "auto-admin@example.com", role_name="Admin")
    req = _request(
        db,
        org,
        requirements="Coverage needed: Photo",
        event_date=date.today() + timedelta(days=30),
    )
    media = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_PENDING,
    )

    with patch(
        "app.services.notification_events.notify_documentation_request_status"
    ) as notify:
        assert maybe_auto_complete_documentation_request(db, req.id) is False
        db.refresh(req)
        assert req.status == "approved"

        media_crud.set_approval(db, media, status=APPROVAL_APPROVED)
        assert maybe_auto_complete_documentation_request(db, req.id) is True
        db.refresh(req)
        assert req.status == "completed"
        notify.assert_called_once()

        from app.crud import event_calendar as event_cal_crud

        cal = event_cal_crud.get_event_for_request(db, req.id)
        assert cal is not None
        assert (cal.status or "").lower() == "completed"

        assert maybe_auto_complete_documentation_request(db, req.id) is False
        assert notify.call_count == 1
