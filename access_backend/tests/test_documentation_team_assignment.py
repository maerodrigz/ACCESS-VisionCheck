"""Manage Team: one active photo/video, replacements, availability (isolated DB)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.crud import assignment as assignment_crud
from app.database import Base, get_db
from app.models.assignment_constants import ACCEPTED, DECLINED, PENDING_ACCEPTANCE
from app.models.documentation_request import DocumentationRequest
from app.models.request_assignment import RequestAssignment
from app.models.role import Role
from app.models.user import User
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
    role_name: str = "Member",
    active: bool = True,
    status: str = "approved",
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
    db: Session, requestor: User, *, status: str = "approved", days: int = 14
) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="Team Assign Event",
        description="Desc",
        event_date=date.today() + timedelta(days=days),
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


def _admin_client(db: Session) -> tuple[TestClient, User]:
    admin = _user(db, "team-admin@example.com", role_name="Admin")
    admin_role = admin.role

    def override_db():
        yield db

    def override_admin():
        admin.role = admin_role
        return admin

    from app.api.deps import require_admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_admin] = override_admin
    return TestClient(app, base_url="http://127.0.0.1"), admin


@contextmanager
def _notify_patches():
    with (
        patch("app.services.notification_events.notify_task_assigned") as notify_task,
        patch(
            "app.services.notification_events.notify_requestor_coverage_assigned"
        ) as notify_req,
    ):
        yield notify_task, notify_req


def test_assign_one_photographer_and_one_videographer(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-team@example.com", role_name="Organization")
    photo = _user(db, "photo1@example.com")
    video = _user(db, "video1@example.com")
    req = _request(db, org)

    with _notify_patches() as (notify_task, notify_req):
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"photographer_id": photo.id, "videographer_id": video.id},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["assignments"]) == 2
    assert notify_task.call_count == 2
    assert notify_req.call_count == 2
    roles = {a["task_role"] for a in body["assignments"]}
    assert roles == {"photographer", "videographer"}


def test_same_member_cannot_fill_both_roles(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-same@example.com", role_name="Organization")
    member = _user(db, "both@example.com")
    req = _request(db, org)
    resp = client.post(
        f"/api/admin/service-requests/{req.id}/assign-team",
        json={"photographer_id": member.id, "videographer_id": member.id},
    )
    assert resp.status_code == 400
    assert "different" in str(resp.json().get("detail", "")).lower()


def test_second_photographer_blocked_while_active(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-2p@example.com", role_name="Organization")
    p1 = _user(db, "p1@example.com")
    p2 = _user(db, "p2@example.com")
    req = _request(db, org)

    with _notify_patches():
        first = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"photographer_id": p1.id},
        )
        assert first.status_code == 200, first.text
        second = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"photographer_id": p2.id},
        )
    assert second.status_code == 400
    assert "active photographer" in str(second.json().get("detail", "")).lower()


def test_second_videographer_blocked_while_active(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-2v@example.com", role_name="Organization")
    v1 = _user(db, "v1@example.com")
    v2 = _user(db, "v2@example.com")
    req = _request(db, org)

    with _notify_patches():
        assert (
            client.post(
                f"/api/admin/service-requests/{req.id}/assign-team",
                json={"videographer_id": v1.id},
            ).status_code
            == 200
        )
        second = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"videographer_id": v2.id},
        )
    assert second.status_code == 400
    assert "active videographer" in str(second.json().get("detail", "")).lower()


def test_declined_photographer_replacement_links(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "org-rep@example.com", role_name="Organization")
    old = _user(db, "old-photo@example.com")
    new = _user(db, "new-photo@example.com")
    req = _request(db, org)

    declined = RequestAssignment(
        request_id=req.id,
        member_id=old.id,
        assigned_by=admin.id,
        task_role="photographer",
        status=DECLINED,
        decline_reason="schedule_conflict",
    )
    db.add(declined)
    db.commit()
    db.refresh(declined)

    with _notify_patches():
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={
                "photographer_id": new.id,
                "replaces_photographer_assignment_id": declined.id,
            },
        )
    assert resp.status_code == 200, resp.text
    created_id = resp.json()["assignments"][0]["assignment_id"]
    row = assignment_crud.get(db, created_id)
    assert row is not None
    assert row.replaces_assignment_id == declined.id
    assert declined.status == DECLINED


def test_replace_both_roles_keeps_separate_links(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "org-both-rep@example.com", role_name="Organization")
    old_p = _user(db, "old-p@example.com")
    old_v = _user(db, "old-v@example.com")
    new_p = _user(db, "new-p@example.com")
    new_v = _user(db, "new-v@example.com")
    req = _request(db, org)

    d_photo = RequestAssignment(
        request_id=req.id,
        member_id=old_p.id,
        assigned_by=admin.id,
        task_role="photographer",
        status=DECLINED,
    )
    d_video = RequestAssignment(
        request_id=req.id,
        member_id=old_v.id,
        assigned_by=admin.id,
        task_role="videographer",
        status=DECLINED,
    )
    db.add_all([d_photo, d_video])
    db.commit()
    db.refresh(d_photo)
    db.refresh(d_video)

    with _notify_patches():
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={
                "photographer_id": new_p.id,
                "videographer_id": new_v.id,
                "replaces_photographer_assignment_id": d_photo.id,
                "replaces_videographer_assignment_id": d_video.id,
            },
        )
    assert resp.status_code == 200, resp.text
    by_role = {a["task_role"]: a for a in resp.json()["assignments"]}
    assert by_role["photographer"]["replaces_assignment_id"] == d_photo.id
    assert by_role["videographer"]["replaces_assignment_id"] == d_video.id


def test_single_assign_endpoint_preserves_replaces_id(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "org-single@example.com", role_name="Organization")
    old = _user(db, "old-v2@example.com")
    new = _user(db, "new-v2@example.com")
    req = _request(db, org)
    declined = RequestAssignment(
        request_id=req.id,
        member_id=old.id,
        assigned_by=admin.id,
        task_role="videographer",
        status=DECLINED,
    )
    db.add(declined)
    db.commit()
    db.refresh(declined)

    with _notify_patches():
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign",
            json={
                "member_id": new.id,
                "task_role": "videographer",
                "replaces_assignment_id": declined.id,
            },
        )
    assert resp.status_code == 200, resp.text
    row = assignment_crud.get(db, resp.json()["assignment_id"])
    assert row is not None
    assert row.replaces_assignment_id == declined.id


def test_unavailable_member_rejected(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "org-unavail@example.com", role_name="Organization")
    busy = _user(db, "busy@example.com")
    other_org = _user(db, "other-org@example.com", role_name="Organization")
    req = _request(db, org, days=10)
    conflict_req = _request(db, other_org, days=10)
    db.add(
        RequestAssignment(
            request_id=conflict_req.id,
            member_id=busy.id,
            assigned_by=admin.id,
            task_role="photographer",
            status=ACCEPTED,
        )
    )
    db.commit()

    with _notify_patches():
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"photographer_id": busy.id},
        )
    assert resp.status_code == 400
    assert "unavailable" in str(resp.json().get("detail", "")).lower()


def test_inactive_and_non_member_rejected(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-bad@example.com", role_name="Organization")
    inactive = _user(db, "inactive@example.com", active=False)
    pending = _user(db, "pending-m@example.com", status="pending")
    admin_user = _user(db, "not-member@example.com", role_name="Admin")
    req = _request(db, org)

    for member_id in (inactive.id, pending.id, admin_user.id):
        resp = client.post(
            f"/api/admin/service-requests/{req.id}/assign-team",
            json={"photographer_id": member_id},
        )
        assert resp.status_code in (400, 404), resp.text


def test_completed_request_cannot_assign(db: Session) -> None:
    client, _ = _admin_client(db)
    org = _user(db, "org-done@example.com", role_name="Organization")
    member = _user(db, "late@example.com")
    req = _request(db, org, status="completed")
    resp = client.post(
        f"/api/admin/service-requests/{req.id}/assign-team",
        json={"photographer_id": member.id},
    )
    assert resp.status_code == 400
    assert "approved" in str(resp.json().get("detail", "")).lower()


def test_assignment_history_preserved_after_replacement(db: Session) -> None:
    client, admin = _admin_client(db)
    org = _user(db, "org-hist@example.com", role_name="Organization")
    old = _user(db, "hist-old@example.com")
    new = _user(db, "hist-new@example.com")
    req = _request(db, org)
    declined = RequestAssignment(
        request_id=req.id,
        member_id=old.id,
        assigned_by=admin.id,
        task_role="photographer",
        status=DECLINED,
        decline_reason="unable_to_attend",
    )
    db.add(declined)
    db.commit()
    declined_id = declined.id

    with _notify_patches():
        assert (
            client.post(
                f"/api/admin/service-requests/{req.id}/assign-team",
                json={
                    "photographer_id": new.id,
                    "replaces_photographer_assignment_id": declined_id,
                },
            ).status_code
            == 200
        )

    rows = assignment_crud.list_for_request(db, req.id)
    assert len(rows) == 2
    declined_row = next(r for r in rows if r.id == declined_id)
    assert declined_row.status == DECLINED
    assert declined_row.decline_reason == "unable_to_attend"
    active = next(r for r in rows if r.status == PENDING_ACCEPTANCE)
    assert active.member_id == new.id
    assert active.replaces_assignment_id == declined_id
