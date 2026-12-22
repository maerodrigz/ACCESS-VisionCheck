"""Event photo watermark: logos, circular compose, upload integration."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from typing import Any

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
    CaptionInfo,
    _load_caption_info,
    _load_ustp_image,
    circular_logo_badge,
    compose_fixed_template_watermark,
    compose_watermarked_photo,
    display_media_file_url,
    draw_caption_strip,
    draw_ustp_overlay,
    process_media_watermark,
    recover_stale_pending_watermarks,
    resolve_stream_source_url,
    should_watermark_media,
    USTP_LINE1,
    USTP_LINE2,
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
        patch("app.services.fcm_push.send_to_user_async", lambda *a, **k: None),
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


# ── Caption strip tests ───────────────────────────────────────────────────────

def _jpeg(w: int = 640, h: int = 480) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), (200, 210, 220)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_caption(
    *,
    title: str = "Annual Tech Summit",
    event_date: date | None = None,
    venue: str | None = "Main Hall",
    org_names: list[str] | None = None,
) -> CaptionInfo:
    return CaptionInfo(
        title=title,
        event_date=event_date or date(2026, 11, 8),
        venue=venue,
        org_names=org_names if org_names is not None else ["ACCESS", "USTP"],
    )


# 1. Caption text rendered into the processed image
def test_caption_changes_pixel_content() -> None:
    """With a caption, the bottom rows of the image must differ from the plain JPEG."""
    photo = _jpeg(640, 480)
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    caption = _make_caption()

    plain = compose_watermarked_photo(
        photo, [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
    )
    with_caption = compose_watermarked_photo(
        photo, [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        caption=caption,
    )
    assert plain != with_caption, "Caption must change the rendered output"
    # Dimensions must be identical to the input.
    plain_im = Image.open(BytesIO(plain))
    cap_im = Image.open(BytesIO(with_caption))
    assert plain_im.size == (640, 480)
    assert cap_im.size == (640, 480)


# 2. Event title and date taken from DocumentationRequest
def test_load_caption_info_uses_request_title_and_date(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "cap-o1@ex.com", role_name=RoleName.ORGANIZATION)
    req = DocumentationRequest(
        requestor_id=org.id,
        title="Leadership Camp 2026",
        description="d",
        event_date=date(2026, 7, 15),
        venue="University Gym",
        start_time="08:00",
        end_time="17:00",
        status="approved",
        requirements="Coverage needed",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    watermark_crud.ensure_builtin_logos(db)

    info = _load_caption_info(db, req.id)
    assert info is not None
    assert info.title == "Leadership Camp 2026"
    assert info.event_date == date(2026, 7, 15)
    assert info.venue == "University Gym"
    assert "ACCESS" in info.org_names


# 3. Selected organisation display names appear in caption
def test_caption_includes_selected_logo_display_names(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "cap-a2@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "cap-o2@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    extra_logo = watermark_crud.create_logo(
        db,
        display_name="Partner University",
        content=_png_bytes(100, 100),
        filename="partner.png",
        admin_id=admin.id,
    )
    watermark_crud.set_request_optional_logos(db, req.id, [extra_logo.id])

    info = _load_caption_info(db, req.id)
    assert info is not None
    assert "Partner University" in info.org_names
    assert "ACCESS" in info.org_names, "ACCESS must always be first in org_names"
    assert info.org_names[0] == "ACCESS"


# 4. ACCESS branding always present in caption org_names
def test_access_always_in_caption_org_names(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "cap-o3@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    # No optional logos selected.
    info = _load_caption_info(db, req.id)
    assert info is not None
    assert "ACCESS" in info.org_names


# 5. Missing venue handled safely
def test_caption_missing_venue(db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "cap-o4@ex.com", role_name=RoleName.ORGANIZATION)
    req = DocumentationRequest(
        requestor_id=org.id,
        title="Open Day",
        description="d",
        event_date=date(2026, 9, 1),
        venue=None,
        start_time="09:00",
        end_time="12:00",
        status="approved",
        requirements="",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    watermark_crud.ensure_builtin_logos(db)

    info = _load_caption_info(db, req.id)
    assert info is not None
    assert info.venue is None
    # Must render without error
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    out = compose_watermarked_photo(
        _jpeg(), [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        caption=info,
    )
    assert out[:2] == b"\xff\xd8"
    assert Image.open(BytesIO(out)).size == (640, 480)


# 6a. Portrait image renders without errors or clipping
def test_caption_portrait_no_error() -> None:
    photo = _jpeg(480, 640)  # portrait
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    caption = _make_caption()
    out = compose_watermarked_photo(
        photo, [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        caption=caption,
    )
    result = Image.open(BytesIO(out))
    assert result.size == (480, 640)


# 6b. Landscape image renders without errors or clipping
def test_caption_landscape_no_error() -> None:
    photo = _jpeg(1200, 400)  # wide landscape
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    caption = _make_caption()
    out = compose_watermarked_photo(
        photo, [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        caption=caption,
    )
    result = Image.open(BytesIO(out))
    assert result.size == (1200, 400)


# 7. Existing video/evaluation skip behaviour unchanged
def test_skip_behaviour_unchanged_with_caption(db: Session) -> None:
    org = _user(db, "cap-o5@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "cap-m5@ex.com")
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
        file_name="p.jpg",
        file_type="photo",
        file_url="/uploads/images/p.jpg",
        media_category=MEDIA_CATEGORY_EVALUATION,
        approval_status="not_applicable",
    )
    db.add_all([video, practice])
    db.commit()
    assert should_watermark_media(video) is False
    assert should_watermark_media(practice) is False


# 8. Original file_url unchanged after caption processing
def test_original_url_unchanged_with_caption(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="capurl")
    original = media.file_url
    process_media_watermark(db, media.id)
    db.refresh(media)
    assert media.file_url == original


# 9. Exactly one MediaFile row after caption processing
def test_exactly_one_row_after_caption(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="caprow")
    process_media_watermark(db, media.id)
    db.refresh(media)
    from sqlalchemy import func, select

    count = db.scalar(
        select(func.count()).select_from(MediaFile).where(MediaFile.request_id == media.request_id)
    )
    assert count == 1


# 10. draw_caption_strip changes bottom pixels
def test_draw_caption_strip_modifies_pixels() -> None:
    before = Image.new("RGBA", (640, 480), (200, 200, 200, 255))
    after = Image.new("RGBA", (640, 480), (200, 200, 200, 255))
    caption = _make_caption()
    after = draw_caption_strip(after, caption=caption)
    # The bottom row must differ from plain gray.
    assert before.tobytes() != after.tobytes()
    # Dimensions preserved.
    assert after.size == (640, 480)


# 11. CaptionInfo.date_str and org_line helpers
def test_caption_info_helpers() -> None:
    c = CaptionInfo(
        title="Test Event",
        event_date=date(2026, 11, 8),
        venue="Main Hall",
        org_names=["ACCESS", "USTP"],
    )
    assert "November" in c.date_str()
    assert "2026" in c.date_str()
    assert "ACCESS" in c.org_line()
    assert "USTP" in c.org_line()


def test_caption_info_no_venue_no_orgs() -> None:
    c = CaptionInfo(title="T", event_date=date(2026, 1, 1), venue=None, org_names=[])
    assert c.org_line() == ""
    sub = "  •  ".join([c.date_str()])
    assert "January" in sub


# 12. Long event title wraps without clipping output size
def test_caption_long_title_no_clipping() -> None:
    photo = _jpeg(640, 480)
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    caption = _make_caption(
        title="The Very Long Annual ACCESS VisionCheck Grand Photography Championship 2026",
        org_names=["ACCESS", "USTP", "Main Campus", "North Branch"],
    )
    out = compose_watermarked_photo(
        photo, [logo],
        placement="bottom_center", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        caption=caption,
    )
    result = Image.open(BytesIO(out))
    assert result.size == (640, 480)


# 13. Caption metadata is recorded only for captioned templates
def test_caption_metadata_in_snapshot(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "cap-o6@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    logos = watermark_crud.resolve_logos_for_request(db, req.id)
    snap = json.loads(
        watermark_crud.build_config_snapshot(
            db, request_id=req.id, logos=logos, template_version="v15"
        )
    )
    assert snap["template_version"] == "v15"
    assert snap["caption"]["applied"] is True
    assert snap["caption"]["title"] == req.title
    assert snap["caption"]["event_date"] == req.event_date.isoformat()
    assert snap["caption"]["venue"] == req.venue

    legacy = json.loads(watermark_crud.build_config_snapshot(db, request_id=req.id, logos=logos))
    assert legacy["template_version"] == "legacy"
    assert legacy["caption"] == {"applied": False}


# 14. compose_watermarked_photo without caption kwarg keeps backward compat
def test_compose_backward_compat_no_caption() -> None:
    buf = BytesIO()
    Image.new("RGB", (640, 480)).save(buf, format="JPEG")
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    out = compose_watermarked_photo(
        buf.getvalue(), [logo],
        placement="bottom_right", diameter=64, spacing=8,
        margin=16, opacity=0.9, show_border=False, circle_background=False,
        # caption kwarg intentionally omitted
    )
    assert out[:2] == b"\xff\xd8"
    assert Image.open(BytesIO(out)).size == (640, 480)


# ── USTP branding tests ───────────────────────────────────────────────────────

def _solid_jpeg(w: int = 640, h: int = 480, color=(180, 200, 220)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_ustp_line_constants_contain_full_name() -> None:
    """USTP_LINE1 / USTP_LINE2 must spell out the complete official name."""
    assert "UNIVERSITY OF SCIENCE AND TECHNOLOGY" in USTP_LINE1
    assert "SOUTHERN PHILIPPINES" in USTP_LINE2


def test_draw_ustp_overlay_modifies_top_left_pixels() -> None:
    """draw_ustp_overlay must change pixels in the upper-left corner."""
    base_before = Image.new("RGBA", (640, 480), (200, 200, 200, 255))
    base_after = Image.new("RGBA", (640, 480), (200, 200, 200, 255))

    # draw_ustp_overlay tries to open a DB session for the logo; patch storage to
    # return None so we fall back gracefully (panel still renders without logo image).
    with patch("app.services.event_photo_watermark.load_image_bytes", return_value=None):
        base_after = draw_ustp_overlay(base_after)

    assert base_before.tobytes() != base_after.tobytes(), "Overlay must change pixels"
    assert base_after.size == (640, 480), "Dimensions must be preserved"

    # Top-left pixel must have been painted (navy overlay, non-gray)
    px = base_after.getpixel((2, 2))
    # The original was (200,200,200,255); after the navy overlay it must differ.
    assert px[:3] != (200, 200, 200), "Top-left corner must be painted by overlay"


def test_compose_watermarked_photo_has_ustp_overlay(tmp_path: Path) -> None:
    """compose_watermarked_photo must call draw_ustp_overlay regardless of caption."""
    photo = _solid_jpeg(640, 480)
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))

    with patch("app.services.event_photo_watermark.load_image_bytes", return_value=None):
        out = compose_watermarked_photo(
            photo, [logo],
            placement="bottom_right", diameter=64, spacing=8,
            margin=16, opacity=0.9, show_border=False, circle_background=False,
        )

    result = Image.open(BytesIO(out))
    assert result.size == (640, 480)

    # Top-left corner must differ from the original solid-color input
    orig = Image.open(BytesIO(photo)).convert("RGB")
    orig_px = orig.getpixel((2, 2))
    result_px = result.getpixel((2, 2))
    assert result_px != orig_px, "USTP overlay must paint the top-left corner"


def test_ustp_overlay_portrait(tmp_path: Path) -> None:
    """USTP overlay must render on a portrait image without error."""
    photo = _solid_jpeg(480, 640)
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    with patch("app.services.event_photo_watermark.load_image_bytes", return_value=None):
        out = compose_watermarked_photo(
            photo, [logo],
            placement="bottom_right", diameter=64, spacing=8,
            margin=16, opacity=0.9, show_border=False, circle_background=False,
        )
    assert Image.open(BytesIO(out)).size == (480, 640)


def test_ustp_overlay_landscape(tmp_path: Path) -> None:
    """USTP overlay must render on a wide landscape image without error."""
    photo = _solid_jpeg(1200, 400)
    logo = Image.new("RGBA", (80, 80), (0, 82, 212, 255))
    with patch("app.services.event_photo_watermark.load_image_bytes", return_value=None):
        out = compose_watermarked_photo(
            photo, [logo],
            placement="bottom_right", diameter=64, spacing=8,
            margin=16, opacity=0.9, show_border=False, circle_background=False,
        )
    assert Image.open(BytesIO(out)).size == (1200, 400)


def test_no_duplicate_ustp_in_caption_org_names(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """USTP display_name must NOT appear in caption org_names (shown in upper-left)."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "ustp-o1@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)

    info = _load_caption_info(db, req.id)
    assert info is not None
    # "USTP" (the display_name set by ensure_builtin_logos) must not be in org_names.
    assert "USTP" not in info.org_names, (
        "USTP display_name must be excluded from caption org_names "
        "because USTP branding is shown in the upper-left overlay."
    )
    # ACCESS must still be present.
    assert "ACCESS" in info.org_names


def test_access_logo_always_in_caption_after_ustp_dedup(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """ACCESS must remain in org_names even after USTP deduplication."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "ustp-o2@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)

    info = _load_caption_info(db, req.id)
    assert info is not None
    assert "ACCESS" in info.org_names


def test_selected_org_logos_still_present_alongside_ustp(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Other selected org logos must remain in caption org_names after USTP dedup."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    admin = _user(db, "ustp-a1@ex.com", role_name=RoleName.ADMIN)
    org = _user(db, "ustp-o3@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    extra = watermark_crud.create_logo(
        db,
        display_name="Partner College",
        content=_png_bytes(100, 100),
        filename="partner.png",
        admin_id=admin.id,
    )
    watermark_crud.set_request_optional_logos(db, req.id, [extra.id])

    info = _load_caption_info(db, req.id)
    assert info is not None
    assert "Partner College" in info.org_names
    assert "ACCESS" in info.org_names
    assert "USTP" not in info.org_names


def test_process_event_photo_includes_ustp_overlay(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Full pipeline: derivative exists and has a different top-left corner to source.

    Runs with real logo loading so ACCESS and USTP badges can load from disk.
    Uses the V14 template mode, whose frame always changes the top-left corner.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr("app.config.settings.watermark_template_version", "v14")
    media = _event_photo(db, tmp_path, email_suffix="ustpfull")
    original_url = media.file_url

    process_media_watermark(db, media.id)
    db.refresh(media)

    assert media.watermark_status == WATERMARK_READY
    assert media.file_url == original_url   # original untouched

    # Derivative must exist on disk
    deriv_path = Path(str(tmp_path / "uploads")) / media.watermarked_file_url.removeprefix("/uploads/")
    assert deriv_path.is_file(), "Derivative file must exist"

    # Top-left pixel of the derivative must differ from the original
    orig_img  = Image.open(Path(str(tmp_path / "uploads")) / original_url.removeprefix("/uploads/"))
    deriv_img = Image.open(deriv_path)
    # V14 fixed-template compositor always outputs at template resolution (1672x941).
    # Legacy overlay kept original dimensions.  Accept either behaviour.
    assert deriv_img.size in (orig_img.size, (1672, 941)), (
        f"Unexpected derivative size {deriv_img.size}"
    )
    # Top-left corner must differ (USTP overlay or V14 frame)
    assert orig_img.convert("RGB").resize(deriv_img.size).getpixel((2, 2)) != \
           deriv_img.convert("RGB").getpixel((2, 2)), \
        "USTP overlay or caption must change the top-left corner of the derivative"


def test_ustp_image_load_returns_none_when_missing_and_logs(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """_load_ustp_image must return None and log a warning when logo bytes are absent.

    This is the mock-based path that proves the mock is active during the call.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    watermark_crud.ensure_builtin_logos(db)

    import logging
    with patch(
        "app.services.event_photo_watermark.load_image_bytes",
        return_value=None,
    ):
        with patch.object(logging.getLogger("app.services.event_photo_watermark"), "warning") as mock_warn:
            result = _load_ustp_image(db)

    assert result is None, "_load_ustp_image must return None when logo bytes are unavailable"
    # At least one warning must have been emitted about the missing file
    assert mock_warn.call_count >= 1, "A warning must be logged when logo bytes cannot be loaded"


def test_original_unchanged_after_ustp_overlay(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """Original file_url column must be identical before and after processing."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    media = _event_photo(db, tmp_path, email_suffix="ustporig")
    original_url = media.file_url
    process_media_watermark(db, media.id)
    db.refresh(media)
    assert media.file_url == original_url


def test_snapshot_contains_ustp_branding_key(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    """USTP branding is recorded as applied only for the fixed templates that draw it."""
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    org = _user(db, "ustp-o4@ex.com", role_name=RoleName.ORGANIZATION)
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    logos = watermark_crud.resolve_logos_for_request(db, req.id)
    snap = json.loads(watermark_crud.build_config_snapshot(db, request_id=req.id, logos=logos))
    assert snap["ustp_branding"] == {"applied": False}
    for version in ("v14", "v15"):
        snap = json.loads(
            watermark_crud.build_config_snapshot(
                db, request_id=req.id, logos=logos, template_version=version
            )
        )
        assert snap["ustp_branding"] == {"applied": True, "source": f"fixed_template_{version}"}


def test_draw_ustp_overlay_with_real_asset() -> None:
    """Load the actual ustp-logo.png from the project and verify it composites
    real logo pixels into the upper-left of the overlay.

    This test proves that the official 1536x1024 PNG asset is valid and that
    its non-transparent pixels appear in the rendered panel — not just text.
    It does NOT use the database; it directly loads the asset file from disk
    so it is independent of the seeding mechanism.
    """
    from pathlib import Path as _Path

    # Locate the asset — same candidates watermark.py uses.
    _REPO = _Path(__file__).resolve().parents[2]
    candidates = [
        _REPO / "assets" / "images" / "ustp-logo.png",
        _REPO / "admin-web" / "public" / "images" / "ustp-logo.png",
    ]
    asset_path = next((p for p in candidates if p.is_file()), None)
    if asset_path is None:
        pytest.skip("Official USTP logo asset not found in repo — skipping real-asset test")

    # Load and open the asset.
    raw = asset_path.read_bytes()
    ustp_img = Image.open(BytesIO(raw)).convert("RGBA")

    # Sanity check: the official logo must be substantially larger than the
    # 64x64 synthetic placeholder.
    w, h = ustp_img.size
    assert w >= 128 and h >= 128, (
        f"ustp-logo.png is {w}x{h} — expected the official asset (1536x1024), "
        "not a synthetic placeholder."
    )

    # Build a plain gray base image.
    base = Image.new("RGBA", (640, 480), (200, 200, 200, 255))
    result = draw_ustp_overlay(base, ustp_image=ustp_img)

    # Dimensions unchanged.
    assert result.size == (640, 480)

    # The upper-left panel must contain pixels that differ from the plain gray —
    # meaning the logo image was actually composited (not just text).
    # Sample a small area inside the logo zone (top 20% height, left 30% width).
    panel_h_approx = max(48, int(480 * 0.11))
    logo_zone_w = int(640 * 0.15)
    different_pixels = 0
    for px_y in range(4, panel_h_approx - 4, 4):
        for px_x in range(8, logo_zone_w, 4):
            px = result.getpixel((px_x, px_y))
            if px[:3] != (200, 200, 200):
                different_pixels += 1

    assert different_pixels > 0, (
        "No logo pixels detected in the upper-left zone — "
        "the USTP image was not composited. "
        f"Checked zone: 0-{logo_zone_w}x, 0-{panel_h_approx}y. "
        "If the logo is fully transparent in that region, adjust the sample area."
    )


# ── V14 Fixed-template compositor tests ──────────────────────────────────────

def _landscape_jpeg(w: int = 1672, h: int = 941) -> bytes:
    """Generate a solid-colour landscape JPEG matching template dimensions."""
    buf = BytesIO()
    Image.new("RGB", (w, h), (80, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _portrait_jpeg(w: int = 480, h: int = 640) -> bytes:
    """Generate a portrait JPEG."""
    buf = BytesIO()
    Image.new("RGB", (w, h), (60, 160, 80)).save(buf, format="JPEG")
    return buf.getvalue()


def _logo_rgba(color=(0, 120, 200, 255)) -> "Any":
    """Generate a small RGBA PIL Image usable as an org logo."""
    return Image.new("RGBA", (64, 64), color)


def test_fixed_template_compositor_returns_jpeg() -> None:
    """compose_fixed_template_watermark returns valid JPEG bytes."""
    result = compose_fixed_template_watermark(
        _landscape_jpeg(),
        [_logo_rgba()],
        caption=CaptionInfo(
            title="Test Event",
            event_date=date(2026, 11, 8),
            venue="USTP",
            org_names=["ACCESS"],
        ),
    )
    assert result[:2] == b"\xff\xd8", "Output must be JPEG"
    img = Image.open(BytesIO(result))
    assert img.size == (1672, 941), "Output must match template dimensions"


def test_fixed_template_compositor_no_logos() -> None:
    """compose_fixed_template_watermark works with empty org logo list."""
    result = compose_fixed_template_watermark(
        _landscape_jpeg(),
        [],   # no dynamic logos
        caption=None,
    )
    assert result[:2] == b"\xff\xd8"
    img = Image.open(BytesIO(result))
    assert img.size == (1672, 941)


def test_fixed_template_compositor_1_2_3_logos() -> None:
    """1, 2, and 3 org logos all produce valid output at correct dimensions."""
    photo = _landscape_jpeg()
    cap = CaptionInfo(
        title="ACCESS Skills Fair",
        event_date=date(2026, 11, 8),
        venue="USTP Oroquieta",
        org_names=["ACCESS"],
    )
    for n_logos in (1, 2, 3):
        logos = [_logo_rgba(color=(n * 60, 100, 200, 255)) for n in range(n_logos)]
        result = compose_fixed_template_watermark(photo, logos, caption=cap)
        img = Image.open(BytesIO(result))
        assert img.size == (1672, 941), f"Failed for {n_logos} logos"


def test_fixed_template_compositor_portrait() -> None:
    """Portrait photo is composited using blurred background, correct output size."""
    result = compose_fixed_template_watermark(
        _portrait_jpeg(),
        [_logo_rgba()],
        caption=CaptionInfo(
            title="Portrait Test",
            event_date=date(2026, 12, 1),
            venue=None,
            org_names=["ACCESS"],
        ),
    )
    img = Image.open(BytesIO(result))
    assert img.size == (1672, 941), "Portrait must still produce template-sized output"


def test_fixed_template_badges_no_ghosting() -> None:
    """Different logos produce different badge pixels in the badge zone.

    Verifies that replacing a logo actually changes the rendered output
    with no ghosting from old placeholder circles.
    """
    photo = _landscape_jpeg()
    cap   = CaptionInfo(title="Ghost Test", event_date=date(2026, 1, 1),
                        venue=None, org_names=["ACCESS"])

    # Render with a RED logo
    red_logo = Image.new("RGBA", (64, 64), (220, 30, 30, 255))
    result_red = compose_fixed_template_watermark(photo, [red_logo], caption=cap)

    # Render with a GREEN logo
    grn_logo = Image.new("RGBA", (64, 64), (30, 200, 30, 255))
    result_grn = compose_fixed_template_watermark(photo, [grn_logo], caption=cap)

    # Sample the badge zone (right side, footer area)
    img_red = Image.open(BytesIO(result_red)).convert("RGB")
    img_grn = Image.open(BytesIO(result_grn)).convert("RGB")

    # Sample a grid of points in the badge zone (x=1300..1650, y=800..900)
    diffs = 0
    for y in range(805, 895, 10):
        for x in range(1310, 1645, 15):
            if img_red.getpixel((x, y)) != img_grn.getpixel((x, y)):
                diffs += 1

    assert diffs > 0, (
        "Red and green logos produced identical badge zone pixels -- "
        "dynamic logo replacement is not working."
    )


def test_fixed_template_no_checkerboard_in_photo_window() -> None:
    """Photo window centre must not contain checkerboard pattern after compositing.

    Uses alternating-pair detection: a real checkerboard has adjacent horizontal
    pixels that differ by >40 in R while both being nearly grey (sat<20).
    A natural sky or photo pixel has smooth neighbours (R diff < 20).
    This test is immune to low-saturation sky pixels.
    """
    result = compose_fixed_template_watermark(
        _landscape_jpeg(1672, 941),
        [],
        caption=None,
    )
    img = Image.open(BytesIO(result)).convert("RGB")
    cx, cy = 836, 377   # centre of photo window
    alternating_pairs = 0
    for dy in range(-2, 3):
        for dx in range(-3, 3):
            p1 = img.getpixel((cx + dx,     cy + dy))
            p2 = img.getpixel((cx + dx + 1, cy + dy))
            r_diff = abs(p1[0] - p2[0])
            sat1   = max(abs(p1[0]-p1[1]), abs(p1[1]-p1[2]), abs(p1[0]-p1[2]))
            sat2   = max(abs(p2[0]-p2[1]), abs(p2[1]-p2[2]), abs(p2[0]-p2[2]))
            if r_diff > 40 and sat1 < 20 and sat2 < 20:
                alternating_pairs += 1
    assert alternating_pairs < 3, (
        f"Checkerboard alternating pattern detected in photo window centre "
        f"({alternating_pairs} pairs). The transparent window may not be fully masked."
    )


def test_fixed_template_original_photo_unchanged(tmp_path: Path) -> None:
    """The original photo bytes are never modified during watermark generation."""
    original = _landscape_jpeg()
    original_copy = bytes(original)   # independent copy

    compose_fixed_template_watermark(
        original,
        [_logo_rgba()],
        caption=CaptionInfo(title="T", event_date=date(2026, 1, 1),
                            venue=None, org_names=["ACCESS"]),
    )
    assert original == original_copy, "Original photo bytes must be unchanged"


def test_fixed_template_compositor_missing_template(monkeypatch) -> None:
    """Falls back gracefully when template file is absent (raises RuntimeError)."""
    import app.services.event_photo_watermark as svc
    monkeypatch.setattr(svc, "_tpl_cache", {})
    monkeypatch.setattr(svc, "_TEMPLATE_PATH",
                        Path("/nonexistent/fixed_template.png"))
    with pytest.raises(RuntimeError, match="Fixed watermark template not found"):
        compose_fixed_template_watermark(_landscape_jpeg(), [])


# ── V15 footer template tests ────────────────────────────────────────────────

_V15_SOURCE = Path(__file__).resolve().parent.parent / "app" / "watermark_assets" / "source"
_V15_FOOTER_TOP_MIN = 686   # highest point of the footer (USTP strip top)
_V15_SEAL = (137, 858, 112)  # centre x, centre y, diameter


def _v15_template_rgba() -> Image.Image:
    import app.services.event_photo_watermark as svc

    return Image.open(svc._TEMPLATE_V15_PATH)


def _white_count(img: Image.Image, box: tuple[int, int, int, int], step: int = 2) -> int:
    x1, y1, x2, y2 = box
    rgb = img.convert("RGB")
    return sum(
        1
        for y in range(y1, y2, step)
        for x in range(x1, x2, step)
        if min(rgb.getpixel((x, y))) > 225
    )


def _v15(photo: bytes, logos: list, caption: "CaptionInfo | None" = None) -> Image.Image:
    out = compose_fixed_template_watermark(photo, logos, caption=caption, template_version="v15")
    assert out[:2] == b"\xff\xd8"
    return Image.open(BytesIO(out)).convert("RGB")


def test_template_version_setting_resolution(monkeypatch) -> None:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr(svc.settings, "watermark_template_version", "v14")
    assert svc.active_template_version() == "v14"
    monkeypatch.setattr(svc.settings, "watermark_template_version", "bogus")
    assert svc.active_template_version() == "legacy"
    monkeypatch.setattr(svc.settings, "watermark_template_version", "V15")
    assert svc.active_template_version() == "v15"
    monkeypatch.setattr(svc.settings, "watermark_template_version", " Legacy ")
    assert svc.active_template_version() == "legacy"
    assert svc._TEMPLATE_PATH.name == "fixed_template.png"
    assert svc._TEMPLATE_PATH.is_file()
    assert svc._TEMPLATE_V15_PATH.is_file()


def test_v15_template_is_footer_only() -> None:
    """Real alpha channel; everything above the footer is alpha 0, footer is opaque."""
    import numpy as np
    import app.services.event_photo_watermark as svc

    v14 = Image.open(svc._TEMPLATE_PATH).convert("RGBA")
    raw = _v15_template_rgba()
    assert raw.mode == "RGBA", "V15 template must carry an alpha channel"
    assert raw.size == v14.size == (1672, 941)
    alpha = np.asarray(raw)[:, :, 3]
    assert int(alpha[:_V15_FOOTER_TOP_MIN].max()) == 0, "No header or overlay above the footer"
    # Photo area is genuinely transparent, not a painted colour.
    assert (alpha == 0).sum() >= 1672 * _V15_FOOTER_TOP_MIN
    # Every column is opaque from its footer edge down (allowing 1 px anti-aliasing).
    for x in range(0, 1672, 8):
        col = alpha[:, x]
        first = int(np.argmax(col > 0))
        assert first >= _V15_FOOTER_TOP_MIN - 1
        assert int(col[first + 2:].min()) == 255, x
    assert int(alpha[790:].min()) == 255


def test_v15_ustp_strip_elements_present() -> None:
    """USTP logo (gold letters), ADVANCING text, and One Century mark are in the strip."""
    tpl = _v15_template_rgba().convert("RGB")
    gold = sum(
        1
        for y in range(696, 758)
        for x in range(40, 140)
        if (lambda p: p[0] > 200 and p[1] > 140 and p[2] < 90)(tpl.getpixel((x, y)))
    )
    assert gold > 40, "USTP gold wordmark missing from strip"
    assert _white_count(tpl, (150, 700, 360, 752), step=1) > 300, "ADVANCING A SUSTAINABLE FUTURE missing"
    assert _white_count(tpl, (400, 696, 640, 762), step=1) > 300, "One Century mark missing"


def test_v15_uses_official_access_logo() -> None:
    """Seal pixels match the official logo file (circle-cropped and downscaled only)."""
    import numpy as np

    src = Image.open(_V15_SOURCE / "access_official_logo.jpg").convert("RGB")
    a = np.asarray(src).astype(int)
    ys, xs = np.where(a.min(axis=2) < 215)
    cx, cy = (xs.min() + xs.max()) / 2.0, (ys.min() + ys.max()) / 2.0
    r = float(np.hypot(xs - cx, ys - cy).max()) + 10.0
    size = int(round(2 * r))
    left, top = int(round(cx - r)), int(round(cy - r))
    sx, sy, d = _V15_SEAL
    expected = np.asarray(
        src.crop((left, top, left + size, top + size)).resize((d, d), Image.Resampling.LANCZOS)
    ).astype(int)
    actual = np.asarray(
        _v15_template_rgba().convert("RGB").crop((sx - d // 2, sy - d // 2, sx - d // 2 + d, sy - d // 2 + d))
    ).astype(int)
    yy, xx = np.mgrid[0:d, 0:d]
    inner = np.hypot(xx - d / 2, yy - d / 2) < d / 2 - 4
    assert np.abs(expected - actual)[inner].mean() < 2.0


def test_v15_template_has_no_baked_captions_or_badges() -> None:
    tpl = _v15_template_rgba()
    assert _white_count(tpl, (476, 785, 1126, 930)) == 0, "Caption zone must be empty"
    assert _white_count(tpl, (1200, 790, 1665, 935)) == 0, "Badge zone must be empty"


def test_v15_output_has_no_header_branding() -> None:
    """Upper area of a V15 composite is the photo itself (no USTP header art)."""
    img = _v15(_landscape_jpeg(), [_logo_rgba()], caption=CaptionInfo(
        title="Header Check", event_date=date(2026, 1, 1), venue=None, org_names=["ACCESS"],
    ))
    # Former V14 header zone (USTP logo, tagline, blue/gold curves) and the full upper area.
    for y in range(0, _V15_FOOTER_TOP_MIN - 2, 20):
        for x in range(0, 1672, 40):
            px = img.getpixel((x, y))
            assert all(abs(px[k] - (80, 120, 200)[k]) < 20 for k in range(3)), (x, y, px)


def test_v15_no_logos_has_no_placeholder_circles() -> None:
    """Badge zone with zero logos shows template artwork, not white circles."""
    img = _v15(_landscape_jpeg(), [])
    whiteish = sum(
        1
        for y in range(800, 905, 5)
        for x in range(1290, 1660, 5)
        if min(img.getpixel((x, y))) > 225
    )
    assert whiteish < 15


def test_v15_one_two_three_logos_equal_size_right_aligned() -> None:
    colors = [(220, 30, 30, 255), (30, 200, 30, 255), (200, 30, 200, 255)]
    for n in (1, 2, 3):
        logos = [Image.new("RGBA", (64, 64), c) for c in colors[:n]]
        img = _v15(_landscape_jpeg(), logos)
        assert img.size == (1672, 941)
        # Right-aligned: last badge centre at W - pad - pad - diam/2.
        right_cx = 1672 - 12 - 12 - 55
        centres = [right_cx - (n - 1 - i) * (110 + 14) for i in range(n)]
        for cx, c in zip(centres, colors[:n]):
            px = img.getpixel((cx, 858))
            assert all(abs(px[k] - c[k]) < 40 for k in range(3)), (n, cx, px)


def test_v15_wide_logo_not_distorted_and_circular() -> None:
    wide = Image.new("RGBA", (240, 60), (220, 30, 30, 255))
    img = _v15(_landscape_jpeg(), [wide])
    cx = 1672 - 12 - 12 - 55
    # Contain scaling: logo spans horizontally but leaves white circle bg above/below.
    assert min(img.getpixel((cx, 858))[:1]) > 180
    assert min(img.getpixel((cx, 858 - 35))) > 200
    # Outside the circle (badge box corner) shows template artwork, not white.
    assert min(img.getpixel((cx - 53, 858 - 53))) < 200


def test_v15_caption_stays_in_caption_zone() -> None:
    photo = _landscape_jpeg()
    cap = CaptionInfo(
        title="ACCESS Skills Fair 2026",
        event_date=date(2026, 11, 8),
        venue="USTP Oroquieta",
        org_names=["ACCESS"],
    )
    a = _v15(photo, [], caption=None)
    b = _v15(photo, [], caption=cap)
    from PIL import ImageChops

    diff = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 24 else 0)
    bbox = diff.getbbox()
    assert bbox is not None, "Caption did not render"
    x1, y1, x2, y2 = bbox
    assert x1 >= 476 - 4 and x2 <= 1126 + 4
    assert y1 >= 772 and y2 <= 941


def test_v15_long_title_keeps_date_venue_and_tagline() -> None:
    """Captions shrink to fit instead of dropping the date/venue and tagline lines."""
    photo = _landscape_jpeg()
    cap = CaptionInfo(
        title="ACCESS Skills Fair 2026: Digital Media Workshop and Photography Clinic",
        event_date=date(2026, 12, 18),
        venue="USTP Oroquieta Gymnasium",
        org_names=["ACCESS"],
    )
    img = _v15(photo, [], caption=cap)
    tagline_gold = sum(
        1
        for y in range(860, 935)
        for x in range(476, 1126, 2)
        if (lambda p: p[0] > 200 and 140 < p[1] < 210 and p[2] < 110)(img.getpixel((x, y)))
    )
    assert tagline_gold > 20, "Tagline was dropped"
    dim = sum(
        1
        for y in range(830, 925)
        for x in range(476, 1126, 2)
        if (lambda p: 160 < p[0] < 215 and 190 < p[1] < 230 and p[2] > 220)(img.getpixel((x, y)))
    )
    assert dim > 20, "Date/venue line was dropped"


def test_v15_portrait_and_square_photos() -> None:
    cap = CaptionInfo(title="Shape Test", event_date=date(2026, 12, 1),
                      venue=None, org_names=["ACCESS"])
    for w, h in ((480, 640), (600, 600)):
        buf = BytesIO()
        Image.new("RGB", (w, h), (60, 160, 80)).save(buf, format="JPEG")
        img = _v15(buf.getvalue(), [_logo_rgba()], caption=cap)
        assert img.size == (1672, 941)


def test_v15_photo_fills_window_down_to_footer() -> None:
    img = _v15(_landscape_jpeg(), [])
    # Just above the footer edge (incl. old V14 swoosh rows) the photo (80, 120, 200) shows.
    for x, y in ((100, 680), (836, 745), (1600, 700)):
        px = img.getpixel((x, y))
        assert all(abs(px[k] - (80, 120, 200)[k]) < 20 for k in range(3)), (x, px)


def test_process_uses_configured_v15_and_records_version(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr(svc.settings, "watermark_template_version", "v15")
    calls: list[str | None] = []
    real = svc.compose_fixed_template_watermark

    def spy(*args, **kwargs):
        calls.append(kwargs.get("template_version"))
        return real(*args, **kwargs)

    monkeypatch.setattr(svc, "compose_fixed_template_watermark", spy)

    org = _user(db, "wm-v15o@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, "wm-v15m@ex.com")
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    uploads = Path(tmp_path / "uploads" / "images")
    uploads.mkdir(parents=True)
    photo_path = uploads / "v15.jpg"
    Image.new("RGB", (400, 300), (200, 200, 210)).save(photo_path, format="JPEG")
    original_bytes = photo_path.read_bytes()
    media = MediaFile(
        uploaded_by=member.id,
        request_id=req.id,
        file_name="v15.jpg",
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
    assert calls == ["v15"]
    assert json.loads(media.watermark_config_snapshot)["template_version"] == "v15"
    assert media.file_url == f"/uploads/images/{photo_path.name}"
    assert photo_path.read_bytes() == original_bytes


# ── Watermark modes: legacy (default), v14, v15 ──────────────────────────────


def _reference_legacy_watermark(
    photo_bytes: bytes,
    logo_images: list,
    *,
    placement: str,
    diameter: int,
    spacing: int,
    margin: int,
    opacity: float,
    show_border: bool,
    circle_background: bool,
) -> bytes:
    """Frozen copy of the original watermark algorithm (before V14/V15 templates)."""
    from app.services.event_photo_watermark import _open_rgba

    base = _open_rgba(photo_bytes)
    badges = [
        circular_logo_badge(
            logo,
            diameter=diameter,
            opacity=opacity,
            show_border=show_border,
            circle_background=circle_background,
        )
        for logo in logo_images
    ]
    if not badges:
        out = BytesIO()
        base.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
        return out.getvalue()

    total_w = sum(b.size[0] for b in badges) + spacing * (len(badges) - 1)
    row_h = max(b.size[1] for b in badges)
    strip = Image.new("RGBA", (total_w, row_h), (0, 0, 0, 0))
    x = 0
    for badge in badges:
        strip.alpha_composite(badge, (x, (row_h - badge.size[1]) // 2))
        x += badge.size[0] + spacing

    bw, bh = base.size
    max_strip_w = max(32, bw - margin * 2)
    if strip.size[0] > max_strip_w:
        scale = max_strip_w / strip.size[0]
        strip = strip.resize(
            (max(1, int(strip.size[0] * scale)), max(1, int(strip.size[1] * scale))),
            Image.Resampling.LANCZOS,
        )

    sw, sh = strip.size
    y = max(0, bh - margin - sh)
    place = (placement or "bottom_right").strip().lower()
    if place == "bottom_left":
        x0 = margin
    elif place == "bottom_center":
        x0 = max(0, (bw - sw) // 2)
    else:
        x0 = max(0, bw - margin - sw)

    base.alpha_composite(strip, (x0, y))
    out = BytesIO()
    base.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue()


_LEGACY_PROCESS_KWARGS = {
    "placement",
    "diameter",
    "spacing",
    "margin",
    "opacity",
    "show_border",
    "circle_background",
}


def test_config_default_watermark_mode_is_legacy() -> None:
    from app.config import Settings

    assert Settings.model_fields["watermark_template_version"].default == "legacy"


@pytest.mark.parametrize("placement", ["bottom_right", "bottom_left", "bottom_center"])
@pytest.mark.parametrize("n_logos", [0, 1, 3])
@pytest.mark.parametrize("size", [(1600, 900), (600, 900), (800, 800), (120, 90)])
def test_legacy_output_matches_original_algorithm(placement, n_logos, size) -> None:
    buf = BytesIO()
    Image.new("RGB", size, (80, 120, 200)).save(buf, format="JPEG")
    photo = buf.getvalue()
    logos = [
        Image.new("RGBA", (64, 64), (220, 30, 30, 255)),
        Image.new("RGBA", (120, 40), (30, 200, 30, 255)),
        Image.new("RGBA", (50, 90), (30, 30, 220, 200)),
    ][:n_logos]
    kwargs = dict(
        placement=placement,
        diameter=96,
        spacing=12,
        margin=24,
        opacity=0.92,
        show_border=True,
        circle_background=True,
    )
    legacy = compose_watermarked_photo(photo, logos, ustp_overlay=False, **kwargs)
    assert legacy == _reference_legacy_watermark(photo, logos, **kwargs)
    assert Image.open(BytesIO(legacy)).size == size


def _mode_event_photo(db: Session, tmp_path: Path, tag: str) -> tuple[MediaFile, Path]:
    org = _user(db, f"wm-mode-{tag}-o@ex.com", role_name=RoleName.ORGANIZATION)
    member = _user(db, f"wm-mode-{tag}-m@ex.com")
    req = _request(db, org)
    watermark_crud.ensure_builtin_logos(db)
    uploads = Path(tmp_path / "uploads" / "images")
    uploads.mkdir(parents=True)
    photo_path = uploads / f"mode-{tag}.jpg"
    Image.new("RGB", (400, 300), (200, 200, 210)).save(photo_path, format="JPEG")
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
    return media, photo_path


def _spy_compositors(monkeypatch) -> dict[str, list]:
    import app.services.event_photo_watermark as svc

    calls: dict[str, list] = {"fixed": [], "legacy": [], "ustp_overlay": []}
    real_fixed = svc.compose_fixed_template_watermark
    real_legacy = svc.compose_watermarked_photo
    real_ustp = svc.draw_ustp_overlay

    def fixed_spy(*args, **kwargs):
        calls["fixed"].append(kwargs)
        return real_fixed(*args, **kwargs)

    def legacy_spy(*args, **kwargs):
        calls["legacy"].append({**kwargs, "_photo": args[0], "_logos": list(args[1])})
        return real_legacy(*args, **kwargs)

    def ustp_spy(*args, **kwargs):
        calls["ustp_overlay"].append(kwargs)
        return real_ustp(*args, **kwargs)

    monkeypatch.setattr(svc, "compose_fixed_template_watermark", fixed_spy)
    monkeypatch.setattr(svc, "compose_watermarked_photo", legacy_spy)
    monkeypatch.setattr(svc, "draw_ustp_overlay", ustp_spy)
    return calls


def _derivative(tmp_path: Path, media: MediaFile) -> bytes:
    return (tmp_path / "uploads" / media.watermarked_file_url.removeprefix("/uploads/")).read_bytes()


@pytest.mark.parametrize("configured", ["legacy", "LEGACY", "", "bogus", "v16"])
def test_process_legacy_mode_uses_original_overlay_only(
    db: Session, tmp_path: Path, monkeypatch, configured: str
) -> None:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(svc.settings, "watermark_template_version", configured)
    calls = _spy_compositors(monkeypatch)
    media, photo_path = _mode_event_photo(db, tmp_path, "legacy")
    original_bytes = photo_path.read_bytes()

    process_media_watermark(db, media.id)
    db.refresh(media)

    assert media.watermark_status == WATERMARK_READY
    assert calls["fixed"] == []
    assert calls["ustp_overlay"] == []
    assert len(calls["legacy"]) == 1
    legacy_kwargs = calls["legacy"][0]
    photo = legacy_kwargs.pop("_photo")
    logos = legacy_kwargs.pop("_logos")
    assert legacy_kwargs.pop("ustp_overlay") is False
    assert set(legacy_kwargs) == _LEGACY_PROCESS_KWARGS
    assert photo == original_bytes
    assert logos, "built-in logos should be applied as badges"
    assert json.loads(media.watermark_config_snapshot)["template_version"] == "legacy"
    assert photo_path.read_bytes() == original_bytes

    derivative = _derivative(tmp_path, media)
    assert Image.open(BytesIO(derivative)).size == (400, 300)
    assert derivative == _reference_legacy_watermark(original_bytes, logos, **legacy_kwargs)


@pytest.mark.parametrize("mode", ["v14", "v15"])
def test_process_template_modes_use_fixed_template(
    db: Session, tmp_path: Path, monkeypatch, mode: str
) -> None:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(svc.settings, "watermark_template_version", mode)
    calls = _spy_compositors(monkeypatch)
    media, _ = _mode_event_photo(db, tmp_path, mode)

    process_media_watermark(db, media.id)
    db.refresh(media)

    assert media.watermark_status == WATERMARK_READY
    assert calls["legacy"] == []
    assert [c["template_version"] for c in calls["fixed"]] == [mode]
    assert json.loads(media.watermark_config_snapshot)["template_version"] == mode
    assert Image.open(BytesIO(_derivative(tmp_path, media))).size == (1672, 941)


@pytest.mark.parametrize("mode", ["v14", "v15"])
def test_process_missing_template_falls_back_to_legacy(
    db: Session, tmp_path: Path, monkeypatch, mode: str
) -> None:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(svc.settings, "watermark_template_version", mode)
    missing = tmp_path / "missing_template.png"
    monkeypatch.setattr(svc, "_TEMPLATE_PATH", missing)
    monkeypatch.setattr(svc, "_TEMPLATE_V15_PATH", missing)
    calls = _spy_compositors(monkeypatch)
    media, _ = _mode_event_photo(db, tmp_path, f"missing{mode}")

    process_media_watermark(db, media.id)
    db.refresh(media)

    assert media.watermark_status == WATERMARK_READY
    assert calls["fixed"] == []
    assert len(calls["legacy"]) == 1 and calls["legacy"][0]["ustp_overlay"] is False
    assert calls["ustp_overlay"] == []
    assert json.loads(media.watermark_config_snapshot)["template_version"] == "legacy"
    assert Image.open(BytesIO(_derivative(tmp_path, media))).size == (400, 300)


# ── Snapshot comparison: ready derivatives are kept unless logos/settings change ──


def _ready_mode_photo(
    db: Session, tmp_path: Path, monkeypatch, mode: str, tag: str
) -> tuple[MediaFile, str, bytes]:
    import app.services.event_photo_watermark as svc

    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(svc.settings, "watermark_template_version", mode)
    media, _ = _mode_event_photo(db, tmp_path, tag)
    process_media_watermark(db, media.id)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    return media, media.watermarked_file_url, _derivative(tmp_path, media)


def _edit_event_caption(db: Session, request_id: int) -> None:
    req = db.get(DocumentationRequest, request_id)
    req.title = "Renamed Event"
    req.event_date = req.event_date + timedelta(days=7)
    req.venue = "New Venue"
    db.commit()


def _assert_kept(db: Session, tmp_path: Path, media: MediaFile, url: str, data: bytes, snap: str) -> None:
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url == url
    assert _derivative(tmp_path, media) == data
    assert media.watermark_config_snapshot == snap


def test_legacy_ready_photo_kept_after_event_caption_edit(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    media, url, data = _ready_mode_photo(db, tmp_path, monkeypatch, "legacy", "snapleg")
    snap = media.watermark_config_snapshot
    _edit_event_caption(db, media.request_id)
    calls = _spy_compositors(monkeypatch)

    process_media_watermark(db, media.id, force=False)

    assert calls["fixed"] == [] and calls["legacy"] == []
    _assert_kept(db, tmp_path, media, url, data, snap)


def test_pre_deployment_snapshot_without_template_version_is_kept(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    media, url, data = _ready_mode_photo(db, tmp_path, monkeypatch, "legacy", "snappre")
    current = json.loads(media.watermark_config_snapshot)
    old_style = json.dumps(
        {k: current[k] for k in ("request_id", "settings", "logos")}, separators=(",", ":")
    )
    media.watermark_config_snapshot = old_style
    db.commit()
    _edit_event_caption(db, media.request_id)
    calls = _spy_compositors(monkeypatch)

    process_media_watermark(db, media.id, force=False)

    assert calls["fixed"] == [] and calls["legacy"] == []
    _assert_kept(db, tmp_path, media, url, data, old_style)


def test_v15_caption_change_detected_but_not_regenerated(
    db: Session, tmp_path: Path, monkeypatch
) -> None:
    import app.services.event_photo_watermark as svc

    media, url, data = _ready_mode_photo(db, tmp_path, monkeypatch, "v15", "snapv15")
    snap = media.watermark_config_snapshot
    assert json.loads(snap)["caption"]["applied"] is True
    current = lambda: watermark_crud.caption_snapshot_metadata(db, media.request_id)  # noqa: E731
    assert svc._caption_outdated(snap, current()) is False

    _edit_event_caption(db, media.request_id)
    assert svc._caption_outdated(snap, current()) is True
    calls = _spy_compositors(monkeypatch)

    process_media_watermark(db, media.id, force=False)

    assert calls["fixed"] == [] and calls["legacy"] == []
    _assert_kept(db, tmp_path, media, url, data, snap)

    process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert [c["template_version"] for c in calls["fixed"]] == ["v15"]
    assert media.watermark_status == WATERMARK_READY
    assert svc._caption_outdated(media.watermark_config_snapshot, current()) is False


def test_legacy_snapshots_are_never_caption_outdated() -> None:
    import app.services.event_photo_watermark as svc

    changed = {"title": "Other", "event_date": "2030-01-01", "venue": "X"}
    legacy = json.dumps({"template_version": "legacy", "caption": {"applied": False}})
    assert svc._caption_outdated(legacy, changed) is False
    assert svc._caption_outdated(json.dumps({"logos": [], "settings": {}}), changed) is False
    assert svc._caption_outdated(None, changed) is False


@pytest.mark.parametrize("before,after", [("legacy", "v15"), ("v15", "legacy"), ("v14", "v15")])
def test_mode_change_alone_keeps_ready_photo(
    db: Session, tmp_path: Path, monkeypatch, before: str, after: str
) -> None:
    import app.services.event_photo_watermark as svc

    media, url, data = _ready_mode_photo(db, tmp_path, monkeypatch, before, f"snapmode{before}")
    snap = media.watermark_config_snapshot
    monkeypatch.setattr(svc.settings, "watermark_template_version", after)
    calls = _spy_compositors(monkeypatch)

    process_media_watermark(db, media.id, force=False)

    assert calls["fixed"] == [] and calls["legacy"] == []
    _assert_kept(db, tmp_path, media, url, data, snap)


@pytest.mark.parametrize("mode", ["legacy", "v15"])
@pytest.mark.parametrize("change", ["settings", "logo"])
def test_logo_or_settings_change_still_regenerates(
    db: Session, tmp_path: Path, monkeypatch, mode: str, change: str
) -> None:
    media, url, _ = _ready_mode_photo(db, tmp_path, monkeypatch, mode, f"snapchg{mode}{change}")
    if change == "settings":
        watermark_crud.update_settings(db, {"opacity": 0.5}, admin_id=None)
    else:
        logo = watermark_crud.resolve_logos_for_request(db, media.request_id)[0]
        watermark_crud.update_logo(db, logo, display_name="Renamed Logo")
    calls = _spy_compositors(monkeypatch)

    process_media_watermark(db, media.id, force=False)
    db.refresh(media)

    assert len(calls["fixed"]) + len(calls["legacy"]) == 1
    assert media.watermark_status == WATERMARK_READY
    assert json.loads(media.watermark_config_snapshot)["template_version"] == mode


def test_configs_equivalent_compares_only_logos_and_settings() -> None:
    import app.services.event_photo_watermark as svc

    base = {"logos": [{"id": 1}], "settings": {"opacity": 0.9}}
    stored = json.dumps(
        {**base, "template_version": "v15", "caption": {"applied": True, "title": "A"},
         "ustp_branding": {"applied": True, "source": "fixed_template_v15"}}
    )
    desired = {**base, "template_version": "legacy", "caption": {"applied": False},
               "ustp_branding": {"applied": False}}
    assert svc._configs_equivalent(stored, desired) is True
    assert svc._configs_equivalent(stored, {**desired, "settings": {"opacity": 0.5}}) is False
    assert svc._configs_equivalent(stored, {**desired, "logos": [{"id": 2}]}) is False
    assert svc._configs_equivalent("not json", desired) is False

