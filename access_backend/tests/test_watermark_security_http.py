"""HTTP auth + member display-only stream for watermark security (SQLite only)."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401

from app.core.security import create_access_token
from app.crud import session as session_crud
from app.crud import watermark as watermark_crud
from app.database import Base, get_db
from app.models.documentation_request import DocumentationRequest
from app.models.enums import RoleName, UserStatus
from app.models.media_constants import APPROVAL_APPROVED, MEDIA_CATEGORY_EVENT
from app.models.media_file import MediaFile
from app.models.role import Role
from app.models.user import User
from app.models.watermark_constants import WATERMARK_READY
from app.services.event_photo_watermark import process_media_watermark
from main import app


@pytest.fixture()
def db(tmp_path: Path, monkeypatch) -> Session:
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr("app.config.settings.app_env", "testing")
    monkeypatch.setattr("app.config.settings.supabase_storage_enabled", "false")
    monkeypatch.setattr("app.config.settings.supabase_service_role_key", "")
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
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


def _user(db: Session, email: str, *, role_name: str) -> User:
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


def _token_headers(db: Session, user: User) -> tuple[str, dict[str, str]]:
    token = create_access_token(
        {
            "userId": user.id,
            "name": user.fullname,
            "email": user.email,
            "role": user.role.role_name,
        }
    )
    session_crud.create_session(db, user.id, token)
    return token, {"Authorization": f"Bearer {token}"}


def _client() -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1")


def _png_bytes() -> bytes:
    im = Image.new("RGBA", (80, 40), (0, 120, 200, 255))
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _ready_event_photo(db: Session, tmp_path: Path, uploader: User) -> MediaFile:
    requestor = _user(
        db,
        f"req_{uploader.email}",
        role_name=RoleName.ORGANIZATION,
    )
    req = DocumentationRequest(
        requestor_id=requestor.id,
        title="Sec Event",
        description="d",
        event_date=date.today() + timedelta(days=2),
        venue="Hall",
        start_time="09:00",
        end_time="12:00",
        status="approved",
        requirements="Coverage needed: Photo",
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    watermark_crud.ensure_builtin_logos(db)
    # Point builtin logos at local PNG files under the test upload_dir.
    for logo in watermark_crud.list_logos(db, include_disabled=True):
        rel = f"watermark_logos/{logo.slug or logo.id}.png"
        local = tmp_path / "uploads" / rel
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(_png_bytes())
        logo.file_url = f"/uploads/{rel}"
    db.commit()

    uploads = tmp_path / "uploads" / "images"
    uploads.mkdir(parents=True, exist_ok=True)
    orig = uploads / f"orig_{uploader.id}.jpg"
    Image.new("RGB", (320, 240), (180, 40, 40)).save(orig, format="JPEG")

    media = MediaFile(
        uploaded_by=uploader.id,
        request_id=req.id,
        file_name=orig.name,
        file_type="photo",
        file_url=f"/uploads/images/{orig.name}",
        media_category=MEDIA_CATEGORY_EVENT,
        approval_status=APPROVAL_APPROVED,
    )
    db.add(media)
    db.commit()
    db.refresh(media)

    with patch(
        "app.services.supabase_storage.is_supabase_storage_configured",
        return_value=False,
    ):
        process_media_watermark(db, media.id, force=True)
    db.refresh(media)
    assert media.watermark_status == WATERMARK_READY
    assert media.watermarked_file_url
    assert media.file_url.startswith("/uploads/images/")
    return media

# --- Member stream: display only ---


def test_member_stream_default_and_display_serve_watermarked(
    db: Session, tmp_path: Path
) -> None:
    member = _user(db, "member_stream@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    _, headers = _token_headers(db, member)
    client = _client()

    default = client.get(f"/api/media/{media.id}/stream", headers=headers)
    display = client.get(
        f"/api/media/{media.id}/stream",
        params={"variant": "display"},
        headers=headers,
    )
    assert default.status_code == 200, default.text
    assert display.status_code == 200, display.text
    # Watermarked JPEG should differ from the original on-disk bytes.
    orig_name = Path(media.file_url).name
    orig_bytes = (tmp_path / "uploads" / "images" / orig_name).read_bytes()
    assert default.content != orig_bytes
    assert display.content == default.content
    assert display.content.startswith(b"\xff\xd8")


def test_member_stream_variant_original_forbidden(db: Session, tmp_path: Path) -> None:
    member = _user(db, "member_orig@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    _, headers = _token_headers(db, member)
    client = _client()
    r = client.get(
        f"/api/media/{media.id}/stream",
        params={"variant": "original"},
        headers=headers,
    )
    assert r.status_code == 403
    assert b"original" in r.content.lower()


def test_member_stream_invalid_variant(db: Session, tmp_path: Path) -> None:
    member = _user(db, "member_badvar@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    _, headers = _token_headers(db, member)
    client = _client()
    r = client.get(
        f"/api/media/{media.id}/stream",
        params={"variant": "raw"},
        headers=headers,
    )
    assert r.status_code == 400


def test_admin_stream_original_allowed(db: Session, tmp_path: Path) -> None:
    member = _user(db, "member_for_admin_stream@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    admin = _user(db, "admin_stream_orig@example.com", role_name=RoleName.ADMIN)
    token, headers = _token_headers(db, admin)
    client = _client()

    # Prefer Authorization header.
    r = client.get(
        f"/api/admin/media/{media.id}/stream",
        params={"variant": "original"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    orig_name = Path(media.file_url).name
    orig_bytes = (tmp_path / "uploads" / "images" / orig_name).read_bytes()
    assert r.content == orig_bytes

    # Query token still works for <img> tags when session is active.
    r2 = client.get(
        f"/api/admin/media/{media.id}/stream",
        params={"variant": "original", "access_token": token},
    )
    assert r2.status_code == 200
    assert r2.content == orig_bytes


def test_admin_stream_revoked_session_rejected(db: Session, tmp_path: Path) -> None:
    member = _user(db, "member_rev@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    admin = _user(db, "admin_rev@example.com", role_name=RoleName.ADMIN)
    token, headers = _token_headers(db, admin)
    session_crud.revoke_session_token(db, token)
    client = _client()
    r = client.get(
        f"/api/admin/media/{media.id}/stream",
        params={"variant": "original"},
        headers=headers,
    )
    assert r.status_code == 401
    r2 = client.get(
        f"/api/admin/media/{media.id}/stream",
        params={"access_token": token, "variant": "display"},
    )
    assert r2.status_code == 401


# --- Recovery / retry authorization ---


def test_recover_stale_requires_auth(db: Session) -> None:
    client = _client()
    assert client.post("/api/admin/watermark/recover-stale").status_code == 401
    # Wrong path must not exist as an unauthenticated recovery route.
    assert client.post("/api/watermark/recover-stale").status_code in (401, 404, 405)


def test_recover_stale_member_forbidden(db: Session) -> None:
    member = _user(db, "member_recover@example.com", role_name=RoleName.MEMBER)
    _, headers = _token_headers(db, member)
    client = _client()
    r = client.post("/api/admin/watermark/recover-stale", headers=headers)
    assert r.status_code == 403


def test_recover_stale_admin_active_session_allowed(db: Session) -> None:
    admin = _user(db, "admin_recover@example.com", role_name=RoleName.ADMIN)
    _, headers = _token_headers(db, admin)
    client = _client()
    with patch(
        "app.services.event_photo_watermark.recover_stale_pending_watermarks",
        return_value={"queued": 0, "failed": 0, "skipped": 0},
    ) as mocked:
        r = client.post("/api/admin/watermark/recover-stale", headers=headers)
    assert r.status_code == 200, r.text
    mocked.assert_called_once()


def test_recover_stale_admin_revoked_session_rejected(db: Session) -> None:
    admin = _user(db, "admin_recover_rev@example.com", role_name=RoleName.ADMIN)
    token, headers = _token_headers(db, admin)
    session_crud.revoke_session_token(db, token)
    client = _client()
    r = client.post("/api/admin/watermark/recover-stale", headers=headers)
    assert r.status_code == 401


def test_retry_watermark_auth_matrix(db: Session, tmp_path: Path) -> None:
    member = _user(db, "member_retry@example.com", role_name=RoleName.MEMBER)
    media = _ready_event_photo(db, tmp_path, member)
    client = _client()
    path = f"/api/admin/watermark/media/{media.id}/retry"

    assert client.post(path).status_code == 401

    _, member_headers = _token_headers(db, member)
    assert client.post(path, headers=member_headers).status_code == 403

    admin = _user(db, "admin_retry@example.com", role_name=RoleName.ADMIN)
    token, admin_headers = _token_headers(db, admin)
    with patch(
        "app.api.routes.watermark.process_media_watermark",
        return_value=media,
    ):
        ok = client.post(path, headers=admin_headers)
    assert ok.status_code == 200, ok.text

    session_crud.revoke_session_token(db, token)
    assert client.post(path, headers=admin_headers).status_code == 401


def test_startup_recovery_gated_under_pytest(monkeypatch) -> None:
    from app.services import event_photo_watermark as wm

    called = {"n": 0}

    def _fake_recover(_db):
        called["n"] += 1
        return {"queued": 1, "failed": 0, "skipped": 0}

    monkeypatch.setattr(wm, "recover_stale_pending_watermarks", _fake_recover)
    wm.run_startup_watermark_recovery()
    assert called["n"] == 0
