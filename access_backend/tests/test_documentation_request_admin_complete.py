"""Admin-confirmed documentation request completion gates."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.api.deps import get_current_user, require_admin, require_approved
from app.crud import event_calendar as event_cal_crud
from app.database import Base, get_db
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile
from app.models.role import Role
from app.models.user import User
from app.services.documentation_request_completion import (
    complete_documentation_request,
    evaluate_completion_eligibility,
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
    user.role = role
    return user


def _request(
    db: Session,
    requestor: User,
    *,
    status: str = "approved",
    requirements: str | None = "Coverage needed: Photo",
    event_date: date | None = None,
    end_time: str = "11:00",
) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="Admin Complete Event",
        description="Desc",
        event_date=event_date or (date.today() - timedelta(days=2)),
        venue="Hall A",
        start_time="09:00",
        end_time=end_time,
        requirements=requirements,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    event_cal_crud.sync_calendar_from_request(db, row)
    db.commit()
    return row


def _media(
    db: Session,
    *,
    request_id: int,
    uploader_id: int,
    file_type: str = "photo",
    approval_status: str = APPROVAL_PENDING,
    file_name: str = "shot.jpg",
) -> MediaFile:
    row = MediaFile(
        uploaded_by=uploader_id,
        request_id=request_id,
        file_name=file_name,
        file_type=file_type,
        file_url=f"/uploads/{file_name}",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status=approval_status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _client(db: Session, user: User, *, as_admin: bool) -> TestClient:
    def override_db():
        yield db

    def override_user():
        return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[require_approved] = override_user
    if as_admin:
        app.dependency_overrides[require_admin] = override_user
    return TestClient(app, base_url="http://127.0.0.1")


def test_upcoming_event_cannot_be_marked_complete(db: Session) -> None:
    org = _user(db, "up-org@example.com")
    admin = _user(db, "up-admin@example.com", role_name="Admin")
    req = _request(db, org, event_date=date.today() + timedelta(days=3))
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    summary = evaluate_completion_eligibility(db, req)
    assert summary.eligible is False
    assert summary.schedule_ended is False

    client = _client(db, admin, as_admin=True)
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    assert "end time" in str(resp.json().get("detail", "")).lower()
    db.refresh(req)
    assert req.status == "approved"


def test_ended_event_with_pending_required_media_cannot_complete(db: Session) -> None:
    org = _user(db, "pend-org@example.com")
    admin = _user(db, "pend-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_PENDING,
        file_name="pending.jpg",
    )

    client = _client(db, admin, as_admin=True)
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    assert "pending" in str(resp.json().get("detail", "")).lower()
    db.refresh(req)
    assert req.status == "approved"


def test_ended_event_with_rejected_required_media_cannot_complete(db: Session) -> None:
    org = _user(db, "rej-org@example.com")
    admin = _user(db, "rej-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_REJECTED)

    client = _client(db, admin, as_admin=True)
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    db.refresh(req)
    assert req.status == "approved"


def test_rejected_required_file_blocks_even_with_approved_replacement(db: Session) -> None:
    org = _user(db, "repl-org@example.com")
    admin = _user(db, "repl-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_REJECTED,
        file_name="rejected.jpg",
    )
    _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_APPROVED,
        file_name="replacement.jpg",
    )

    summary = evaluate_completion_eligibility(db, req)
    assert summary.eligible is False
    assert summary.media_ready is False

    client = _client(db, admin, as_admin=True)
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 400
    assert "rejected" in str(resp.json().get("detail", "")).lower()
    db.refresh(req)
    assert req.status == "approved"


def test_ended_event_with_approved_required_media_can_complete(db: Session) -> None:
    org = _user(db, "ok-org@example.com")
    admin = _user(db, "ok-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    with patch(
        "app.services.notification_events.notify_documentation_request_status"
    ) as notify:
        client = _client(db, admin, as_admin=True)
        detail = client.get(f"/api/service-requests/{req.id}")
        assert detail.status_code == 200, detail.text
        completion = detail.json().get("completion") or {}
        assert completion.get("eligible") is True
        assert completion.get("schedule_ended") is True
        assert completion.get("media_ready") is True
        resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
        assert resp.status_code == 200, resp.text
        db.refresh(req)
        assert req.status == "completed"
        cal = event_cal_crud.get_event_for_request(db, req.id)
        assert cal is not None
        assert (cal.status or "").lower() == "completed"
        notify.assert_called_once()

        again = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
        assert again.status_code == 200, again.text
        assert notify.call_count == 1
        db.refresh(req)
        assert req.status == "completed"


def test_non_admin_cannot_complete_request(db: Session) -> None:
    org = _user(db, "member-org@example.com")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=org.id, approval_status=APPROVAL_APPROVED)

    client = _client(db, org, as_admin=False)
    resp = client.patch(f"/api/service-requests/{req.id}", json={"status": "Completed"})
    assert resp.status_code == 403
    db.refresh(req)
    assert req.status == "approved"


def test_media_approval_alone_does_not_complete_request(db: Session) -> None:
    org = _user(db, "appr-org@example.com")
    admin = _user(db, "appr-admin@example.com", role_name="Admin")
    req = _request(db, org)
    media = _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_PENDING)

    client = _client(db, admin, as_admin=True)
    resp = client.patch(
        f"/api/admin/event-media/{media.id}/approval",
        json={"status": "approved"},
    )
    assert resp.status_code == 200, resp.text
    db.refresh(req)
    db.refresh(media)
    assert media.approval_status == APPROVAL_APPROVED
    assert req.status == "approved"
    cal = event_cal_crud.get_event_for_request(db, req.id)
    assert cal is not None
    assert (cal.status or "").lower() != "completed"


def test_legacy_auto_complete_helper_cannot_change_status(db: Session) -> None:
    from app.services.documentation_request_auto_complete import (
        maybe_auto_complete_documentation_request,
    )

    org = _user(db, "legacy-org@example.com")
    admin = _user(db, "legacy-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)
    cal_before = event_cal_crud.get_event_for_request(db, req.id)
    cal_status_before = (cal_before.status or "").lower() if cal_before is not None else None

    assert maybe_auto_complete_documentation_request(db, req.id) is False
    db.refresh(req)
    assert req.status == "approved"
    cal_after = event_cal_crud.get_event_for_request(db, req.id)
    if cal_after is not None:
        assert (cal_after.status or "").lower() == cal_status_before
        assert (cal_after.status or "").lower() != "completed"


def test_backfill_apply_cannot_automatically_complete(db: Session) -> None:
    from app.services.documentation_request_completion_backfill import (
        CompletionBackfillApplyDisabled,
        run_completion_backfill,
    )

    org = _user(db, "bf-block-org@example.com")
    admin = _user(db, "bf-block-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    with pytest.raises(CompletionBackfillApplyDisabled):
        run_completion_backfill(db, dry_run=False)
    db.refresh(req)
    assert req.status == "approved"


def test_complete_updates_request_and_calendar_together(db: Session) -> None:
    org = _user(db, "cal-org@example.com")
    admin = _user(db, "cal-admin@example.com", role_name="Admin")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=admin.id, approval_status=APPROVAL_APPROVED)

    with patch("app.services.notification_events.notify_documentation_request_status"):
        row, transitioned = complete_documentation_request(db, req.id)
    assert transitioned is True
    assert row.status == "completed"
    cal = event_cal_crud.get_event_for_request(db, req.id)
    assert cal is not None
    assert (cal.status or "").lower() == "completed"
