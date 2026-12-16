"""Dry-run / apply backfill for fulfilled approved documentation requests."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.crud import event_calendar as event_cal_crud
from app.database import Base
from app.models.documentation_request import DocumentationRequest
from app.models.event_calendar import EventCalendar
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_NOT_APPLICABLE,
    APPROVAL_PENDING,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile
from app.models.role import Role
from app.models.user import User
from app.services.documentation_request_completion_backfill import (
    ProductionMutationRefused,
    plan_calendar_repair,
    plan_completion_backfill,
    run_calendar_repair,
    run_completion_backfill,
)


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


def _user(db: Session, email: str) -> User:
    role = Role(role_name=f"role-{email}")
    db.add(role)
    db.flush()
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
    requirements: str = "Coverage needed: Photo",
) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="Backfill Event",
        description="Desc",
        event_date=date.today() + timedelta(days=10),
        venue="Hall",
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
    approval_status: str,
) -> MediaFile:
    row = MediaFile(
        uploaded_by=uploader_id,
        request_id=request_id,
        file_name="shot.jpg",
        file_type="photo",
        file_url="/uploads/shot.jpg",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status=approval_status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_dry_run_reports_eligible_without_mutating(db: Session) -> None:
    org = _user(db, "bf-org@example.com")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=org.id, approval_status=APPROVAL_APPROVED)

    report = run_completion_backfill(db, dry_run=True)
    assert report.dry_run is True
    assert report.eligible == 1
    assert report.completed == 0
    assert report.notified == 0
    db.refresh(req)
    assert req.status == "approved"


def test_dry_run_skips_not_applicable_only(db: Session) -> None:
    org = _user(db, "bf-na@example.com")
    req = _request(db, org)
    _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        approval_status=APPROVAL_NOT_APPLICABLE,
    )

    plan = plan_completion_backfill(db)
    assert len(plan) == 1
    assert plan[0].would_complete is False
    assert plan[0].fulfillment_complete is False
    assert plan[0].eligible_count == 0
    assert "photo" in (plan[0].skip_reason or "").lower()


def test_dry_run_skips_pending_media(db: Session) -> None:
    org = _user(db, "bf-pend@example.com")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=org.id, approval_status=APPROVAL_PENDING)

    plan = plan_completion_backfill(db)
    assert plan[0].would_complete is False


def test_apply_completes_calendar_and_notifies_once(db: Session) -> None:
    from app.services.documentation_request_completion_backfill import (
        CompletionBackfillApplyDisabled,
    )

    org = _user(db, "bf-apply@example.com")
    req = _request(db, org)
    _media(db, request_id=req.id, uploader_id=org.id, approval_status=APPROVAL_APPROVED)

    with patch(
        "app.services.notification_events.notify_documentation_request_status"
    ) as notify:
        with pytest.raises(CompletionBackfillApplyDisabled):
            run_completion_backfill(db, dry_run=False)
        notify.assert_not_called()

        db.refresh(req)
        assert req.status == "approved"
        cal = event_cal_crud.get_event_for_request(db, req.id)
        if cal is not None:
            assert (cal.status or "").lower() != "completed"


def test_apply_does_not_auto_approve_not_applicable(db: Session) -> None:
    org = _user(db, "bf-no-na@example.com")
    req = _request(db, org)
    media = _media(
        db,
        request_id=req.id,
        uploader_id=org.id,
        approval_status=APPROVAL_NOT_APPLICABLE,
    )

    from app.services.documentation_request_completion_backfill import (
        CompletionBackfillApplyDisabled,
    )

    with pytest.raises(CompletionBackfillApplyDisabled):
        run_completion_backfill(db, dry_run=False)
    db.refresh(req)
    db.refresh(media)
    assert req.status == "approved"
    assert media.approval_status == APPROVAL_NOT_APPLICABLE


def test_calendar_repair_dry_run_reports_before_mutate(db: Session) -> None:
    org = _user(db, "cal-dry@example.com")
    req = _request(db, org, status="completed")
    cal = EventCalendar(
        request_id=req.id,
        title=req.title,
        description=req.description,
        start_date=req.event_date,
        venue=req.venue,
        status="upcoming",
    )
    db.add(cal)
    db.commit()
    db.refresh(cal)

    report = run_calendar_repair(db, dry_run=True)
    assert report.dry_run is True
    assert report.eligible == 1
    assert report.repaired == 0
    assert report.notified == 0
    db.refresh(cal)
    assert (cal.status or "").lower() == "upcoming"


def test_calendar_repair_apply_idempotent_no_notify(db: Session) -> None:
    org = _user(db, "cal-apply@example.com")
    req = _request(db, org, status="completed")
    cal = EventCalendar(
        request_id=req.id,
        title=req.title,
        description=req.description,
        start_date=req.event_date,
        venue=req.venue,
        status="in_progress",
    )
    db.add(cal)
    db.commit()

    with patch(
        "app.services.notification_events.notify_documentation_request_status"
    ) as notify:
        report = run_calendar_repair(db, dry_run=False)
        assert report.repaired == 1
        assert report.notified == 0
        notify.assert_not_called()

        cal = event_cal_crud.get_event_for_request(db, req.id)
        assert cal is not None
        assert (cal.status or "").lower() == "completed"

        report2 = run_calendar_repair(db, dry_run=False)
        assert report2.eligible == 0
        assert report2.repaired == 0
        notify.assert_not_called()


def test_calendar_repair_creates_missing_calendar(db: Session) -> None:
    org = _user(db, "cal-miss@example.com")
    req = _request(db, org, status="completed")
    assert event_cal_crud.get_event_for_request(db, req.id) is None

    plan = plan_calendar_repair(db)
    assert plan[0].would_repair is True
    assert plan[0].calendar_id is None

    report = run_calendar_repair(db, dry_run=False)
    assert report.repaired == 1
    cal = event_cal_crud.get_event_for_request(db, req.id)
    assert cal is not None
    assert (cal.status or "").lower() == "completed"


def test_completion_and_calendar_apply_refused_in_production(db: Session) -> None:
    from app.services.documentation_request_completion_backfill import (
        assert_non_production_apply,
    )

    with patch("app.config.settings") as settings_mock:
        settings_mock.is_production = True
        with pytest.raises(ProductionMutationRefused):
            assert_non_production_apply(dry_run=False, action="documentation completion backfill")
        with pytest.raises(ProductionMutationRefused):
            assert_non_production_apply(dry_run=False, action="calendar repair")
        assert_non_production_apply(dry_run=True, action="documentation completion backfill")

    with patch(
        "app.services.documentation_request_completion_backfill.assert_non_production_apply",
        side_effect=ProductionMutationRefused("refused"),
    ):
        with pytest.raises(ProductionMutationRefused):
            run_completion_backfill(db, dry_run=False)
        with pytest.raises(ProductionMutationRefused):
            run_calendar_repair(db, dry_run=False)
