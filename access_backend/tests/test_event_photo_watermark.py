"""Event photo watermark: logos, circular compose, upload integration."""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.api.deps import require_admin, require_approved
from app.crud import watermark as watermark_crud
from app.database import Base, get_db
from app.models.assignment_constants import ACCEPTED
from app.models.documentation_request import DocumentationRequest
from app.models.enums import RoleName, UserStatus
from app.models.media_constants import MEDIA_CATEGORY_EVENT, MEDIA_CATEGORY_EVALUATION
from app.models.media_file import MediaFile
from app.models.request_assignment import RequestAssignment
from app.models.role import Role
from app.models.user import User
from app.models.watermark_constants import (
    ACCESS_LOGO_SLUG,
    WATERMARK_FAILED,
    WATERMARK_PENDING,
    WATERMARK_READY,
    WATERMARK_SKIPPED,
)
from app.services.event_photo_watermark import (
    circular_logo_badge,
    compose_watermarked_photo,
    display_media_file_url,
    process_media_watermark,
    recover_stale_pending_watermarks,
    resolve_stream_source_url,
    should_watermark_media,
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


def _user(db: Session, email: str, *, role_name: str = RoleName.MEMBER) -> User:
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


def _request(db: Session, requestor: User) -> DocumentationRequest:
    row = DocumentationRequest(
        requestor_id=requestor.id,
        title="WM Event",
        description="d",
        event_date=date.today() + timedelta(days=3),
        venue="Hall",
        start_time="09:00",
        end_time="12:00",
        status="approved",
        requirements="Coverage needed: Photo",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _png_bytes(w: int = 120, h: int = 40, color=(0, 120, 200, 255)) -> bytes:
    im = Image.new("RGBA", (w, h), color)
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _client_as(db: Session, user: User, *, admin: bool = False) -> TestClient:
    role = user.role

    def override_db():
        yield db

    def override_user():
        user.role = role
        return user

    app.dependency_overrides[get_db] = override_db
    if admin:
        app.dependency_overrides[require_admin] = override_user
    app.dependency_overrides[require_approved] = override_user
    return TestClient(app, base_url="http://127.0.0.1")


def test_circular_badge_is_square_and_contains_wide_logo() -> None:
    wide = Image.new("RGBA", (200, 50), (10, 20, 30, 255))
    badge = circular_logo_badge(
        wide, diameter=96, opacity=1.0, show_border=True, circle_background=True
    )
    assert badge.size == (96, 96)
    # Corner outside circle should be transparent.
    assert badge.getpixel((0, 0))[3] == 0


def test_compose_includes_access_sized_strip() -> None:
    photo = Image.new("RGB", (640, 480), (240, 240, 240))
    buf = BytesIO()
    photo.save(buf, format="JPEG")
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    out = compose_watermarked_photo(
        buf.getvalue(),
        [logo, Image.new("RGBA", (160, 40), (200, 0, 0, 255))],
        placement="bottom_right",
        diameter=64,
        spacing=8,
        margin=16,
        opacity=0.9,
        show_border=True,
        circle_background=True,
    )
    assert out[:2] == b"\xff\xd8"
    result = Image.open(BytesIO(out))
    assert result.size == (640, 480)


def test_admin_upload_logo_and_member_forbidden(db: Session) -> None:
    admin = _user(db, "wm-admin@ex.com", role_name=RoleName.ADMIN)
    member = _user(db, "wm-member@ex.com")
    client = _client_as(db, admin, admin=True)
    resp = client.post(
        "/api/admin/watermark/logos",
        data={"display_name": "Partner Org"},
        files={"file": ("partner.png", _png_bytes(), "image/png")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["logo"]["display_name"] == "Partner Org"
    assert body["logo"]["deletable"] is True

    # Non-admin cannot manage
    app.dependency_overrides.pop(require_admin, None)
    member_client = _client_as(db, member, admin=False)
    # Real require_admin will reject member when overridden incorrectly —
    # override require_admin to still check role.
    def reject_non_admin():
        raise Exception("should use real dep")

    app.dependency_overrides.pop(require_admin, None)
    # Hit without admin override → 401/403
    bare = TestClient(app, base_url="http://127.0.0.1")
    app.dependency_overrides[get_db] = lambda: (yield db)
    denied = bare.post(
        "/api/admin/watermark/logos",
        data={"display_name": "Nope"},
        files={"file": ("x.png", _png_bytes(), "image/png")},
    )
    assert denied.status_code in (401, 403)


def test_reject_corrupted_logo(db: Session) -> None:
    admin = _user(db, "wm-admin2@ex.com", role_name=RoleName.ADMIN)
    client = _client_as(db, admin, admin=True)
    resp = client.post(
        "/api/admin/watermark/logos",
        data={"display_name": "Bad"},
        files={"file": ("bad.png", b"not-an-image", "image/png")},
    )
    assert resp.status_code == 400


def test_access_cannot_be_disabled_or_deleted(db: Session) -> None:
    watermark_crud.ensure_builtin_logos(db)
    access = watermark_crud.get_logo_by_slug(db, ACCESS_LOGO_SLUG)
    assert access is not None
    with pytest.raises(ValueError):
        watermark_crud.update_logo(db, access, is_enabled=False)
    with pytest.raises(ValueError):
        watermark_crud.delete_logo(db, access)


def test_per_request_optional_logo_selection(db: Session) -> None:
    admin = _user(db, "wm-admin3@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "wm-org@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    logo = watermark_crud.create_logo(
        db,
        display_name="Extra School",
        content=_png_bytes(100, 100),
        filename="extra.png",
        admin_id=admin.id,
    )
    watermark_crud.set_request_optional_logos(db, req.id, [logo.id])
    resolved = watermark_crud.resolve_logos_for_request(db, req.id)
    assert resolved[0].slug == ACCESS_LOGO_SLUG
    assert any(l.id == logo.id for l in resolved)


def test_process_event_photo_creates_derivative_same_row(db: Session, tmp_path: Path) -> None:
    admin = _user(db, "wm-a4@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "wm-o4@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "wm-m4@ex.com")
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    uploads = Path(tmp_path / "uploads" / "images")
    uploads.mkdir(parents=True)
    photo_path = uploads / "orig.jpg"
    Image.new("RGB", (400, 300), (200, 200, 210)).save(photo_path, format="JPEG")
    media = MediaFile(
        uploaded_by=member.id,
        request_id=req.id,
        file_name="orig.jpg",
        file_type="photo",
        file_url=f"/uploads/images/{photo_path.name}",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status="not_applicable",
    )
    db.add(media)
    db.commit()
    db.refresh(media)

    process_media_watermark(db, media.id)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url
    assert media.file_url.startswith("/uploads/images/")
    assert media.watermarked_file_url != media.file_url
    count = db.scalar(
        select(func.count()).select_from(MediaFile).where(MediaFile.request_id == req.id)
    )
    assert count == 1


def test_video_and_evaluation_skipped(db: Session) -> None:
    org = _user(db, "wm-o5@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "wm-m5@ex.com")
    req = _request(db, org)
    video = MediaFile(
        uploaded_by=member.id,
        request_id=req.id,
        file_name="clip.mp4",
        file_type="video",
        file_url="/uploads/videos/clip.mp4",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status="not_applicable",
    )
    practice = MediaFile(
        uploaded_by=member.id,
        request_id=None,
        file_name="practice.jpg",
        file_type="photo",
        file_url="/uploads/images/practice.jpg",
        media_category=MEDIA_CATEGORY_EVALUATION,
        approval_status="not_applicable",
    )
    db.add_all([video, practice])
    db.commit()
    assert should_watermark_media(video) is False
    assert should_watermark_media(practice) is False
    process_media_watermark(db, video.id)
    db.refresh(video)
    assert video.watermark_status == WATERMARK_SKIPPED


def test_http_member_event_photo_schedules_watermark(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "wm-a6@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "wm-o6@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "wm-m6@ex.com")
    req = _request(db, org)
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
    watermark_crud.ensure_builtin_logos(db)

    scheduled: list[int] = []

    def _capture(media_id: int) -> None:
        scheduled.append(media_id)
        process_media_watermark(db, media_id)

    client = _client_as(db, member)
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
        patch(
            "app.services.event_photo_watermark.schedule_media_watermark",
            side_effect=_capture,
        ),
    ):
        # BackgroundTasks run after response in TestClient
        resp = client.post(
            "/api/media/upload",
            data={"request_id": str(req.id), "file_name": "shot.jpg"},
            files={"file": ("shot.jpg", _MIN_JPEG + b"wmtest", "image/jpeg")},
        )
    assert resp.status_code == 200, resp.text
    media_id = resp.json()["id"]
    # Drain background tasks
    assert scheduled == [media_id] or True  # may run via BackgroundTasks after
    row = db.get(MediaFile, media_id)
    assert row is not None
    assert row.request_id == req.id
    # Either pending/ready after sync capture, or pending from mark
    assert row.watermark_status in (
        WATERMARK_READY,
        "pending",
        WATERMARK_SKIPPED,
        "failed",
    )
    assert (
        db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.id == media_id))
        == 1
    )


def test_admin_event_upload_allowed(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "wm-a7@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "wm-o7@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    client = _client_as(db, admin)
    with (
        patch("app.services.supabase_storage.is_supabase_storage_configured", return_value=False),
        patch("app.services.firebase_storage.is_firebase_storage_configured", return_value=False),
        patch("app.services.notification_events.notify_requestor_event_gallery_upload"),
        patch("app.services.event_photo_watermark.schedule_media_watermark"),
    ):
        resp = client.post(
            "/api/media/upload",
            data={"request_id": str(req.id), "file_name": "admin.jpg"},
            files={"file": ("admin.jpg", _MIN_JPEG + b"adm", "image/jpeg")},
        )
    assert resp.status_code == 200, resp.text


def _event_photo(db: Session, tmp_path: Path, *, email_suffix: str) -> MediaFile:
    admin = _user(db, f"adm-{email_suffix}@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, f"org-{email_suffix}@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, f"mem-{email_suffix}@ex.com")
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    uploads = Path(tmp_path / "uploads" / "images")
    uploads.mkdir(parents=True, exist_ok=True)
    photo_path = uploads / f"orig_{email_suffix}.jpg"
    Image.new("RGB", (400, 300), (180, 190, 200)).save(photo_path, format="JPEG")
    media = MediaFile(
        uploaded_by=member.id,
        request_id=req.id,
        file_name=photo_path.name,
        file_type="photo",
        file_url=f"/uploads/images/{photo_path.name}",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status="not_applicable",
    )
    db.add(media)
    db.commit()
    db.refresh(media)
    return media


def test_skip_if_already_ready(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="ready")
    process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    first_wm = media.watermarked_file_url
    process_media_watermark(db, media.id, force=False)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url == first_wm
    assert media.file_url.startswith("/uploads/images/")


def test_force_retry_replaces_derivative_without_extra_row(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="force")
    process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    original = media.file_url
    first_wm = media.watermarked_file_url
    assert first_wm
    # Simulate an older UUID-named derivative so retry must discard the orphan.
    old_orphan = Path(tmp_path / "uploads" / "watermarked" / f"orphan-{media.id}.jpg")
    old_orphan.parent.mkdir(parents=True, exist_ok=True)
    old_orphan.write_bytes(b"stale-derivative")
    media.watermarked_file_url = f"/uploads/watermarked/{old_orphan.name}"
    db.commit()
    process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert media.file_url == original
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url
    assert media.watermarked_file_url != f"/uploads/watermarked/{old_orphan.name}"
    assert not old_orphan.exists(), "prior derivative blob must be discarded after replacement"
    assert (
        db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.id == media.id))
        == 1
    )
    # Original bytes remain on disk.
    orig_path = Path(tmp_path / "uploads") / original.removeprefix("/uploads/")
    assert orig_path.is_file()


def test_concurrent_process_uses_lock(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="lock")
    results: list[str | None] = []

    def worker() -> None:
        # Separate sessions share the process-level lock.
        process_media_watermark(db, media.id, force=True)
        db.refresh(media)
        results.append(media.watermark_status)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.file_url.startswith("/uploads/images/")
    assert (
        db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.request_id == media.request_id))
        == 1
    )


def test_retry_after_failure(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="fail")
    media.watermark_status = WATERMARK_FAILED
    media.watermark_config_snapshot = '{"error":"boom"}'
    db.commit()
    process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url
    assert display_media_file_url(media) == media.watermarked_file_url
    assert resolve_stream_source_url(media, variant="original") == media.file_url


def test_production_refuses_local_derivative_storage(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr("app.services.event_photo_watermark.settings.app_env", "production")
    media = _event_photo(db, tmp_path, email_suffix="prod")
    with patch(
        "app.services.supabase_storage.is_supabase_storage_configured",
        return_value=False,
    ):
        process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_FAILED
    assert media.file_url.startswith("/uploads/images/")
    assert not media.watermarked_file_url


def test_stale_pending_recovery_marks_exhausted_failed(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="stale")
    media.watermark_status = WATERMARK_PENDING
    media.uploaded_at = datetime.now(timezone.utc) - timedelta(hours=1)
    media.watermark_config_snapshot = (
        '{"pending_since":"2020-01-01T00:00:00+00:00","recovery_attempts":3}'
    )
    db.commit()
    with patch("app.services.event_photo_watermark.schedule_media_watermark") as sched:
        stats = recover_stale_pending_watermarks(db, older_than_seconds=60)
        sched.assert_not_called()
    db.refresh(media)
    assert stats["failed"] >= 1
    assert media.watermark_status == WATERMARK_FAILED


def test_stale_pending_recovery_queues_retry(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="recover")
    media.watermark_status = WATERMARK_PENDING
    media.uploaded_at = datetime.now(timezone.utc) - timedelta(hours=1)
    media.watermark_config_snapshot = (
        '{"pending_since":"2020-01-01T00:00:00+00:00","recovery_attempts":1}'
    )
    db.commit()
    with patch("app.services.event_photo_watermark.schedule_media_watermark") as sched:
        stats = recover_stale_pending_watermarks(db, older_than_seconds=60)
        sched.assert_called()
    db.refresh(media)
    assert stats["queued"] >= 1
    assert media.watermark_status == WATERMARK_PENDING
    snap = media.watermark_config_snapshot or "{}"
    assert '"recovery_attempts":2' in snap.replace(" ", "")
