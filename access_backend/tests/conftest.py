"""Pytest hooks — isolate DB and Supabase from production credentials."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

_ISOLATED_DB = "access_waverep_test"

# Process-local only: never write .env. Prefer an already-strong JWT_SECRET; otherwise
# install a pytest-only value so Settings() can import when the local .env still has
# a documented insecure placeholder.
_PYTEST_JWT_SECRET = "pytest-access-visioncheck-jwt-secret-do-not-use-in-prod-01"


def _load_backend_dotenv_for_pytest() -> None:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)


def _ensure_strong_jwt_secret_for_pytest() -> None:
    _load_backend_dotenv_for_pytest()
    current = (os.environ.get("JWT_SECRET") or "").strip()
    # Inline check avoids importing app.core before env is ready.
    insecure = {
        "",
        "change_this_secret",
        "access_visioncheck_dev_secret",
        "secret",
        "jwt_secret",
        "your-secret-key",
        "dev-secret",
    }
    if len(current) < 32 or current.lower() in insecure:
        os.environ["JWT_SECRET"] = _PYTEST_JWT_SECRET


def _ensure_pytest_testclient_host_allowed() -> None:
    """Allow Starlette TestClient Host ``testserver`` under pytest only.

    TrustedHostMiddleware stays enabled. Production ALLOWED_HOSTS is unchanged.
    When no .env is present (isolated checkout-index snapshots), Settings defaults
    omit ``testserver`` and TestClient calls return HTTP 400 Invalid host header.
    """
    _load_backend_dotenv_for_pytest()
    current = (os.environ.get("ALLOWED_HOSTS") or "").strip()
    if current == "*":
        return
    parts = [h.strip() for h in current.split(",") if h.strip()]
    if not parts:
        # No env override: do not rely on production LAN Field defaults for pytest.
        parts = [
            "testserver",
            "localhost",
            "127.0.0.1",
            "localhost:3001",
            "127.0.0.1:3001",
        ]
    elif "testserver" not in {p.lower() for p in parts}:
        parts.append("testserver")
    os.environ["ALLOWED_HOSTS"] = ",".join(parts)


_ensure_strong_jwt_secret_for_pytest()
_ensure_pytest_testclient_host_allowed()


def _waverep_database_url() -> str | None:
    if os.environ.get("ACCESS_PYTEST_DB", "").strip() != _ISOLATED_DB:
        return None
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    raw = (os.environ.get("DATABASE_URL") or "").strip().lower()
    if raw.endswith(f"/{_ISOLATED_DB}") or raw.endswith(f"/{_ISOLATED_DB}?") or f"/{_ISOLATED_DB}?" in raw:
        return (os.environ.get("DATABASE_URL") or "").strip()
    from app.migrations.isolated_test_database_url import isolated_test_database_url

    return isolated_test_database_url()


def _rebind_app_database(url: str) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.database as db_mod

    db_mod.engine.dispose()
    db_mod.engine = create_engine(url, pool_pre_ping=True)
    db_mod.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=db_mod.engine)


def _install_memory_sqlite_shared_engine() -> None:
    """Point the shared engine at in-memory SQLite so .env Postgres is never touched.

    Postgres integration suites must set ACCESS_PYTEST_DB=access_waverep_test.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import app.database as db_mod

    db_mod.engine.dispose()
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    db_mod.engine = engine
    db_mod.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def pytest_configure(config) -> None:
    from app.env_isolation import (
        EnvIsolationError,
        database_name_from_url,
        force_disable_supabase_storage_for_pytest,
        refuse_production_like_database_for_pytest,
    )

    marker = os.environ.get("ACCESS_PYTEST_DB", "").strip()
    url = _waverep_database_url()

    if marker and marker != _ISOLATED_DB:
        raise EnvIsolationError(
            f"ACCESS_PYTEST_DB must be {_ISOLATED_DB!r} when set. Passwords are never printed."
        )

    if marker == _ISOLATED_DB:
        if not url:
            raise EnvIsolationError(
                f"ACCESS_PYTEST_DB={_ISOLATED_DB} requires a DATABASE_URL targeting "
                f"{_ISOLATED_DB} only. Passwords are never printed."
            )
        name = database_name_from_url(url)
        if name.lower() != _ISOLATED_DB:
            raise EnvIsolationError(
                f"Refusing pytest database bind: expected {_ISOLATED_DB!r}. "
                "Passwords are never printed."
            )
        refuse_production_like_database_for_pytest(database_url=url)
        os.environ["DATABASE_URL"] = url
        _rebind_app_database(url)
        os.environ["ALLOWED_HOSTS"] = "*"
        from app.config import settings

        settings.allowed_hosts = "*"
    else:
        # No isolated marker: never keep a live pool to developer/production Postgres.
        existing = (os.environ.get("DATABASE_URL") or "").strip()
        if existing and not existing.lower().startswith("sqlite"):
            name = database_name_from_url(existing).lower()
            if name and name != _ISOLATED_DB:
                _install_memory_sqlite_shared_engine()

    # Isolate feature flags that default OFF in Settings Field(...) from a developer
    # .env that enables them for local QA. Opt out with ACCESS_PYTEST_KEEP_FEATURE_FLAGS=1.
    # Does not change production defaults or deployed .env files.
    from app.config import settings as _settings

    if os.environ.get("ACCESS_PYTEST_KEEP_FEATURE_FLAGS", "").strip() != "1":
        _settings.replacement_upload_enabled = False
        _settings.waverep_enabled = False

    # Never upload to production Supabase from pytest (unless explicit test allow + test bucket).
    force_disable_supabase_storage_for_pytest(_settings)
