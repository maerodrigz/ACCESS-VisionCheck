"""Facebook publish requires approval_status=approved for event documentation."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.crud import media as media_crud
from app.database import Base
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_APPROVED,
    APPROVAL_NOT_APPLICABLE,
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    FB_NOT_PUBLISHED,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile
from app.models.role import Role
from app.models.user import User
from app.services.event_facebook_publish import (
    bulk_publish_event_media,
    publish_single_event_media,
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
    role = Role(role_name="Admin")
    db.add(role)
    db.flush()
    user = User(
        email=email,
        fullname="Admin",
        password="x",
        role_id=role.id,
        status="approved",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _request(db: Session, org: User) -> DocumentationRequest:
    row = DocumentationRequest(
        title="FB Event",
        description="d",
        requestor_id=org.id,
        status="approved",
        requirements="Coverage needed: Photo",
        venue="Hall",
        event_date=date.today() + timedelta(days=7),
        start_time="09:00",
        end_time="11:00",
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
    is_best_shot: bool = True,
    file_name: str = "fb-test.jpg",
) -> MediaFile:
    row = MediaFile(
        file_url=f"/uploads/{file_name}",
        file_type="photo",
        file_name=file_name,
        uploaded_by=uploader_id,
        request_id=request_id,
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status=approval_status,
        facebook_publish_status=FB_NOT_PUBLISHED,
        is_best_shot=is_best_shot,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.mark.parametrize(
    "approval_status,expect_substr",
    [
        (APPROVAL_PENDING, "pending"),
        (APPROVAL_REJECTED, "rejected"),
        (APPROVAL_NOT_APPLICABLE, "approved"),
    ],
)
def test_publish_single_blocks_non_approved(
    db: Session, approval_status: str, expect_substr: str
) -> None:
    admin = _user(db, f"fb-{approval_status}@example.com")
    req = _request(db, admin)
    media = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=approval_status,
        is_best_shot=True,
    )
    assert media_crud.is_event_documentation_publishable(media) is False

    result = publish_single_event_media(
        db, media_id=media.id, message="hi", actor=admin
    )
    assert result["status"] == "failed"
    assert expect_substr in result["error"].lower()


def test_publish_single_allows_approved_best_shot(db: Session) -> None:
    admin = _user(db, "fb-ok@example.com")
    req = _request(db, admin)
    media = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_APPROVED,
        is_best_shot=True,
    )
    assert media_crud.is_event_documentation_publishable(media) is True

    with patch(
        "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        return_value="fb_post_1",
    ):
        result = publish_single_event_media(
            db, media_id=media.id, message="hi", actor=admin
        )
    assert result["status"] == "published"
    assert result["facebook_post_id"] == "fb_post_1"


def test_best_shot_does_not_bypass_pending(db: Session) -> None:
    admin = _user(db, "fb-bypass@example.com")
    req = _request(db, admin)
    media = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_PENDING,
        is_best_shot=True,
    )
    result = publish_single_event_media(
        db, media_id=media.id, message=None, actor=admin
    )
    assert result["status"] == "failed"
    assert "pending" in result["error"].lower()


def test_bulk_publish_blocks_pending_publishes_approved(db: Session) -> None:
    admin = _user(db, "fb-bulk@example.com")
    req = _request(db, admin)
    pending = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_PENDING,
        is_best_shot=True,
        file_name="pend.jpg",
    )
    approved = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        approval_status=APPROVAL_APPROVED,
        is_best_shot=True,
        file_name="ok.jpg",
    )

    with patch(
        "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        return_value="fb_bulk_1",
    ):
        out = bulk_publish_event_media(
            db,
            media_ids=[pending.id, approved.id],
            message="batch",
            actor=admin,
        )

    by_id = {r["media_id"]: r for r in out["results"]}
    assert by_id[pending.id]["status"] == "failed"
    assert "pending" in by_id[pending.id]["error"].lower()
    assert by_id[approved.id]["status"] == "published"
