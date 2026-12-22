"""Grouped Facebook feed publishing rules and configuration gates."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.core.security import create_access_token, hash_password
from app.crud import session as session_crud
from app.database import Base, get_db
from app.models.documentation_request import DocumentationRequest
from app.models.facebook_post import FacebookPost
from app.models.media_constants import (
    APPROVAL_APPROVED,
    FB_FAILED,
    FB_NOT_PUBLISHED,
    FB_PUBLISHED,
    FB_PUBLISHING,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile
from app.models.role import Role
from app.models.user import User
from app.services import event_facebook_publish
from app.services.event_facebook_publish import UNEXPECTED_PUBLISH_ERROR, bulk_publish_event_media
from app.services.facebook_service import (
    FacebookServiceError,
    post_grouped_photos_to_feed,
    post_multi_photo_feed_post,
)
from app.services.facebook_token_health import require_facebook_publish_ready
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


def _user(db: Session, email: str, *, role_name: str = "Admin") -> User:
    role = _role(db, role_name)
    user = User(
        email=email,
        fullname="Admin",
        password=hash_password("TestPass123!"),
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
    file_name: str,
    file_type: str = "photo",
) -> MediaFile:
    row = MediaFile(
        file_url=f"/uploads/{file_name}",
        file_type=file_type,
        file_name=file_name,
        uploaded_by=uploader_id,
        request_id=request_id,
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status=APPROVAL_APPROVED,
        facebook_publish_status=FB_NOT_PUBLISHED,
        is_best_shot=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _bearer(db: Session, user: User) -> dict[str, str]:
    token = create_access_token(
        {
            "userId": user.id,
            "name": user.fullname,
            "email": user.email,
            "role": user.role.role_name if user.role else "Admin",
        }
    )
    session_crud.create_session(db, user.id, token)
    return {"Authorization": f"Bearer {token}"}


def _client(db: Session) -> TestClient:
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app)


def test_require_publish_ready_missing_token() -> None:
    with patch(
        "app.services.facebook_token_health.facebook_credentials",
        return_value=("1202339146306816", ""),
    ):
        with pytest.raises(FacebookServiceError) as exc:
            require_facebook_publish_ready()
    assert exc.value.code == "missing_token"


def test_require_publish_ready_missing_page_id() -> None:
    with patch(
        "app.services.facebook_token_health.facebook_credentials",
        return_value=("", "page-token-placeholder"),
    ):
        with pytest.raises(FacebookServiceError) as exc:
            require_facebook_publish_ready()
    assert exc.value.code == "invalid_page_id"


def test_require_publish_ready_rejects_user_token() -> None:
    with (
        patch(
            "app.services.facebook_token_health.facebook_credentials",
            return_value=("1202339146306816", "page-token-placeholder"),
        ),
        patch(
            "app.services.facebook_token_health.inspect_page_token",
            return_value={
                "ok": False,
                "reason": "Token is for another account, not your Page.",
            },
        ),
    ):
        with pytest.raises(FacebookServiceError) as exc:
            require_facebook_publish_ready()
    assert exc.value.code == "invalid_token"
    assert "Page" in str(exc.value)


def test_require_publish_ready_accepts_page_token() -> None:
    with (
        patch(
            "app.services.facebook_token_health.facebook_credentials",
            return_value=("1202339146306816", "page-token-placeholder"),
        ),
        patch(
            "app.services.facebook_token_health.inspect_page_token",
            return_value={"ok": True, "token_subject_id": "1202339146306816"},
        ),
    ):
        require_facebook_publish_ready()


def test_publish_route_returns_sanitized_invalid_token(db: Session) -> None:
    admin = _user(db, "fb-route@example.com")
    client = _client(db)
    with (
        patch(
            "app.api.routes.event_media.require_facebook_publish_ready",
            side_effect=FacebookServiceError(
                "invalid_token",
                "Token is for another account. EAASecretShouldHide",
            ),
        ),
        patch(
            "app.api.routes.event_media.ensure_facebook_publishing_enabled",
        ),
    ):
        resp = client.post(
            "/api/admin/event-media/facebook/publish",
            headers=_bearer(db, admin),
            json={"media_ids": [1, 2, 3]},
        )
    assert resp.status_code == 400, resp.text
    detail = str(resp.json().get("detail", ""))
    assert "EAASecretShouldHide" not in detail
    assert "another account" in detail.lower() or "redacted" in detail.lower()


def test_three_photos_publish_as_one_grouped_feed_post(db: Session) -> None:
    admin = _user(db, "fb-three@example.com")
    req = _request(db, admin)
    photos = [
        _media(db, request_id=req.id, uploader_id=admin.id, file_name=f"p{i}.jpg")
        for i in range(3)
    ]
    with patch(
        "app.services.event_facebook_publish.facebook_service.post_grouped_photos_to_feed",
        return_value=[{"post_id": "page_1", "count": 3}],
    ) as grouped:
        out = bulk_publish_event_media(
            db,
            media_ids=[p.id for p in photos],
            message="batch",
            actor=admin,
        )
    grouped.assert_called_once()
    assert out["succeeded"] == 3
    assert out["failed"] == 0
    assert out["feed_grid"] is True
    assert out["feed_post_count"] == 1
    assert out["fallback_sequential"] is False
    for photo in photos:
        db.refresh(photo)
        assert photo.facebook_publish_status == FB_PUBLISHED
        assert photo.facebook_post_id == "page_1"


def test_grouped_graph_rejection_fails_entire_photo_batch(db: Session) -> None:
    admin = _user(db, "fb-fail@example.com")
    req = _request(db, admin)
    photos = [
        _media(db, request_id=req.id, uploader_id=admin.id, file_name=f"f{i}.jpg")
        for i in range(3)
    ]
    video = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        file_name="clip.mp4",
        file_type="video",
    )
    with (
        patch(
            "app.services.event_facebook_publish.facebook_service.post_grouped_photos_to_feed",
            side_effect=FacebookServiceError("graph_api_error", "Facebook API error (200): rejected"),
        ),
        patch(
            "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        ) as single,
        patch(
            "app.services.facebook_service.post_photos_to_page_album",
        ) as album,
    ):
        out = bulk_publish_event_media(
            db,
            media_ids=[p.id for p in photos] + [video.id],
            message="batch",
            actor=admin,
        )
    single.assert_not_called()
    assert not hasattr(event_facebook_publish, "_publish_photo_group_sequential")
    album.assert_not_called()
    assert out["succeeded"] == 0
    assert out["failed"] == 4
    assert out["fallback_sequential"] is False
    by_id = {row["media_id"]: row for row in out["results"]}
    for photo in photos:
        assert by_id[photo.id]["status"] == "failed"
        db.refresh(photo)
        assert photo.facebook_publish_status == FB_FAILED
    assert by_id[video.id]["status"] == "failed"
    db.refresh(video)
    assert video.facebook_publish_status == FB_NOT_PUBLISHED


def test_more_than_ten_photos_fails_entire_batch_including_video(db: Session) -> None:
    admin = _user(db, "fb-eleven@example.com")
    req = _request(db, admin)
    photos = [
        _media(db, request_id=req.id, uploader_id=admin.id, file_name=f"m{i}.jpg")
        for i in range(11)
    ]
    video = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        file_name="extra.mp4",
        file_type="video",
    )
    with (
        patch(
            "app.services.event_facebook_publish.facebook_service.post_grouped_photos_to_feed",
        ) as grouped,
        patch(
            "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        ) as single,
    ):
        out = bulk_publish_event_media(
            db,
            media_ids=[p.id for p in photos] + [video.id],
            message="batch",
            actor=admin,
        )
    grouped.assert_not_called()
    single.assert_not_called()
    assert out["succeeded"] == 0
    assert out["failed"] == 12
    assert all("maximum of 10" in row["error"] for row in out["results"])
    db.refresh(video)
    assert video.facebook_publish_status == FB_NOT_PUBLISHED


def test_retry_skips_already_published_photos(db: Session) -> None:
    admin = _user(db, "fb-retry@example.com")
    req = _request(db, admin)
    published = _media(db, request_id=req.id, uploader_id=admin.id, file_name="done.jpg")
    published.facebook_publish_status = FB_PUBLISHED
    published.facebook_post_id = "page_old"
    db.commit()
    fresh = [
        _media(db, request_id=req.id, uploader_id=admin.id, file_name=f"n{i}.jpg")
        for i in range(2)
    ]
    with patch(
        "app.services.event_facebook_publish.facebook_service.post_grouped_photos_to_feed",
        return_value=[{"post_id": "page_2", "count": 2}],
    ) as grouped:
        out = bulk_publish_event_media(
            db,
            media_ids=[published.id, fresh[0].id, fresh[1].id],
            message="retry",
            actor=admin,
        )
    grouped.assert_called_once()
    by_id = {row["media_id"]: row for row in out["results"]}
    assert by_id[published.id]["status"] == "skipped"
    assert out["succeeded"] == 2


def test_grouped_feed_refuses_more_than_ten_and_does_not_split() -> None:
    photos = [("https://example.test/a.jpg", None)] * 11
    with pytest.raises(FacebookServiceError) as exc:
        post_grouped_photos_to_feed("caption", photos=photos)
    assert "maximum of 10" in str(exc.value).lower()


def test_incomplete_photo_upload_response_fails_grouped_post() -> None:
    with (
        patch("app.services.facebook_service._page_id", return_value="1202339146306816"),
        patch("app.services.facebook_service._access_token", return_value="page-token-placeholder"),
        patch(
            "app.services.facebook_service._upload_page_photo",
            side_effect=["photo-1", ""],
        ),
    ):
        with pytest.raises(FacebookServiceError) as exc:
            post_multi_photo_feed_post(
                "caption",
                photos=[("https://example.test/a.jpg", None), ("https://example.test/b.jpg", None)],
            )
    assert "photo id" in str(exc.value).lower() or "attachment" in str(exc.value).lower()


def test_inaccessible_image_raises_before_graph_url_fetch(tmp_path: Path) -> None:
    missing = tmp_path / "missing.jpg"
    with (
        patch("app.services.facebook_service._page_id", return_value="1202339146306816"),
        patch("app.services.facebook_service._access_token", return_value="page-token-placeholder"),
        patch("app.services.facebook_service._request_json") as graph,
        patch("app.services.media_file_bytes.read_media_file_bytes", return_value=None),
    ):
        with pytest.raises(FacebookServiceError) as exc:
            post_multi_photo_feed_post(
                "caption",
                photos=[("https://example.test/missing.jpg", missing)],
            )
    graph.assert_not_called()
    assert exc.value.code == "image_unreachable"


def test_successful_grouped_feed_uploads_bytes_and_attaches_ids(tmp_path: Path) -> None:
    photo = tmp_path / "shot.jpg"
    photo.write_bytes(b"\xff\xd8\xfffakejpeg")
    calls: list[tuple[str, str]] = []

    def fake_request(method: str, url: str, data=None, files=None):
        calls.append((method, url))
        if url.endswith("/photos"):
            assert files is not None
            return {"id": f"photo-{len(calls)}"}
        assert "attached_media[0]" in (data or {})
        assert "attached_media[1]" in (data or {})
        assert "attached_media[2]" in (data or {})
        return {"id": "1202339146306816_99"}

    with (
        patch("app.services.facebook_service._page_id", return_value="1202339146306816"),
        patch("app.services.facebook_service._access_token", return_value="page-token-placeholder"),
        patch("app.services.facebook_service._request_json", side_effect=fake_request),
    ):
        post_id = post_multi_photo_feed_post(
            "caption",
            photos=[(None, photo), (None, photo), (None, photo)],
        )
    assert post_id == "1202339146306816_99"
    assert sum(1 for _, url in calls if url.endswith("/photos")) == 3
    assert calls[-1][1].endswith("/feed")


_SENSITIVE_FRAGMENTS = (
    "EAAZsensitivePageToken123",
    "access_token=plainAccessTokenValue",
    "eyJsignedJwtValue",
    "SignatureValue987",
    "X-Amz-Signature",
    "abcdproject.supabase.co",
    "secret_photo.jpg",
    "uploads\\private",
    "/var/app/uploads/private",
)

_SENSITIVE_MESSAGE = (
    "boom EAAZsensitivePageToken123 access_token=plainAccessTokenValue "
    "https://abcdproject.supabase.co/storage/v1/object/sign/access-media/a.jpg"
    "?token=eyJsignedJwtValue&sig=SignatureValue987&X-Amz-Signature=deadbeef "
    "C:\\srv\\access\\uploads\\private\\secret_photo.jpg "
    "/var/app/uploads/private/secret_photo.jpg"
)


def _assert_no_sensitive(text: str | None) -> None:
    for fragment in _SENSITIVE_FRAGMENTS:
        assert fragment not in (text or ""), fragment


def _history(db: Session, admin: User) -> list[dict]:
    resp = _client(db).get(
        "/api/admin/event-media/facebook/history",
        headers=_bearer(db, admin),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_unexpected_single_publish_error_is_not_persisted_or_returned(
    db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    admin = _user(db, "fb-unexpected-single@example.com")
    req = _request(db, admin)
    photo = _media(db, request_id=req.id, uploader_id=admin.id, file_name="single.jpg")
    with (
        caplog.at_level(logging.ERROR, logger="app.services.event_facebook_publish"),
        patch(
            "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
            side_effect=RuntimeError(_SENSITIVE_MESSAGE),
        ),
    ):
        out = bulk_publish_event_media(db, media_ids=[photo.id], message="one", actor=admin)

    row = out["results"][0]
    assert row["status"] == "failed"
    assert row["error"] == UNEXPECTED_PUBLISH_ERROR
    _assert_no_sensitive(str(out))

    db.refresh(photo)
    assert photo.facebook_publish_status == FB_FAILED
    posts = list(db.scalars(select(FacebookPost).where(FacebookPost.media_id == photo.id)))
    assert [p.status for p in posts] == ["failed"]
    assert posts[0].error_message == UNEXPECTED_PUBLISH_ERROR

    history = [h for h in _history(db, admin) if h["media_id"] == photo.id]
    assert history and history[0]["error_message"] == UNEXPECTED_PUBLISH_ERROR
    _assert_no_sensitive(str(history))

    records = [r for r in caplog.records if r.name == "app.services.event_facebook_publish"]
    assert any(
        "error_type=RuntimeError" in r.getMessage() and r.exc_info is not None for r in records
    )


def test_unexpected_grouped_publish_error_is_not_persisted_or_returned(
    db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    admin = _user(db, "fb-unexpected-group@example.com")
    req = _request(db, admin)
    photos = [
        _media(db, request_id=req.id, uploader_id=admin.id, file_name=f"g{i}.jpg")
        for i in range(3)
    ]
    video = _media(
        db,
        request_id=req.id,
        uploader_id=admin.id,
        file_name="group.mp4",
        file_type="video",
    )
    with (
        caplog.at_level(logging.ERROR, logger="app.services.event_facebook_publish"),
        patch(
            "app.services.event_facebook_publish.facebook_service.post_grouped_photos_to_feed",
            side_effect=OSError(_SENSITIVE_MESSAGE),
        ),
        patch(
            "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        ) as single,
    ):
        out = bulk_publish_event_media(
            db,
            media_ids=[p.id for p in photos] + [video.id],
            message="group",
            actor=admin,
        )

    single.assert_not_called()
    assert out["succeeded"] == 0
    assert out["failed"] == 4
    _assert_no_sensitive(str(out))
    by_id = {r["media_id"]: r for r in out["results"]}
    for photo in photos:
        assert by_id[photo.id]["error"] == UNEXPECTED_PUBLISH_ERROR
        db.refresh(photo)
        assert photo.facebook_publish_status == FB_FAILED
    assert by_id[video.id]["status"] == "failed"
    db.refresh(video)
    assert video.facebook_publish_status != FB_PUBLISHING

    posts = list(db.scalars(select(FacebookPost)))
    assert len(posts) == 3
    assert all(p.status == "failed" for p in posts)
    assert all(p.error_message == UNEXPECTED_PUBLISH_ERROR for p in posts)

    history = _history(db, admin)
    assert len(history) == 3
    _assert_no_sensitive(str(history))

    assert any(
        "error_type=OSError" in r.getMessage() and r.exc_info is not None
        for r in caplog.records
        if r.name == "app.services.event_facebook_publish"
    )


def test_unexpected_database_error_rolls_back_before_recording_failure(db: Session) -> None:
    admin = _user(db, "fb-unexpected-db@example.com")
    req = _request(db, admin)
    photo = _media(db, request_id=req.id, uploader_id=admin.id, file_name="dbfail.jpg")

    def failing_mark_success(session: Session, row: FacebookPost, facebook_post_id: str):
        session.add(FacebookPost(media_id=None, message=_SENSITIVE_MESSAGE))
        session.flush()

    with (
        patch(
            "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
            return_value="page_db",
        ),
        patch(
            "app.services.event_facebook_publish.fb_crud.mark_success",
            side_effect=failing_mark_success,
        ),
    ):
        out = bulk_publish_event_media(db, media_ids=[photo.id], message="db", actor=admin)

    assert out["results"][0]["error"] == UNEXPECTED_PUBLISH_ERROR
    _assert_no_sensitive(str(out))
    db.refresh(photo)
    assert photo.facebook_publish_status == FB_FAILED
    posts = list(db.scalars(select(FacebookPost)))
    assert len(posts) == 1
    assert posts[0].status == "failed"
    assert posts[0].error_message == UNEXPECTED_PUBLISH_ERROR


def test_facebook_service_error_still_sanitized_for_single_publish(db: Session) -> None:
    admin = _user(db, "fb-service-error@example.com")
    req = _request(db, admin)
    photo = _media(db, request_id=req.id, uploader_id=admin.id, file_name="svc.jpg")
    with patch(
        "app.services.event_facebook_publish.facebook_service.post_media_to_facebook",
        side_effect=FacebookServiceError(
            "graph_api_error",
            "Facebook API error (190): Invalid token EAAZsensitivePageToken123",
        ),
    ):
        out = bulk_publish_event_media(db, media_ids=[photo.id], message="svc", actor=admin)

    error = out["results"][0]["error"]
    assert "Facebook API error (190)" in error
    assert "[redacted-token]" in error
    assert "EAAZsensitivePageToken123" not in error
    post = db.scalar(select(FacebookPost).where(FacebookPost.media_id == photo.id))
    assert post is not None and post.error_message == error
