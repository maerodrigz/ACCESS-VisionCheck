"""Environment isolation for local/test vs production (DB + Supabase mutations).

Never logs or returns database passwords, service-role keys, or other secrets.
Fail closed for storage-mutating / recovery operations when the environment
cannot be positively identified as production, local, or isolated test.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Mapping
from urllib.parse import urlparse, unquote

ISOLATED_TEST_DB = "access_waverep_test"
ACCESS_PYTEST_DB_ENV = "ACCESS_PYTEST_DB"
ACCESS_ALLOW_SUPABASE_MUTATIONS_ENV = "ACCESS_ALLOW_SUPABASE_MUTATIONS"
ACCESS_PYTEST_ALLOW_SUPABASE_ENV = "ACCESS_PYTEST_ALLOW_SUPABASE"
WATERMARK_STARTUP_RECOVERY_ENV = "WATERMARK_STARTUP_RECOVERY"

# Hostnames treated as local development databases.
_LOCAL_DB_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",
    }
)

# Bucket name must look like a deliberate test/dev bucket when mutations are allowed
# outside APP_ENV=production without the explicit allow flag.
_TESTISH_BUCKET_RE = re.compile(r"(^|[-_])test($|[-_])|(^|[-_])dev($|[-_])|local", re.I)


class EnvIsolationError(RuntimeError):
    """Raised when local/test safeguards refuse an unsafe configuration."""


def _env(environ: Mapping[str, str] | None = None) -> Mapping[str, str]:
    return environ if environ is not None else os.environ


def running_under_pytest(environ: Mapping[str, str] | None = None) -> bool:
    """Detect pytest.

    When ``environ`` is passed explicitly (unit tests simulating production),
    only env markers count. When ``environ`` is omitted (live app code), also
    treat an imported ``pytest`` module as under-test.
    """
    env = _env(environ)
    if env.get("PYTEST_CURRENT_TEST"):
        return True
    if env.get(ACCESS_PYTEST_DB_ENV, "").strip():
        return True
    if environ is None and "pytest" in sys.modules:
        return True
    return False


def database_name_from_url(url: str) -> str:
    """Return only the database name (never userinfo/password)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    # SQLAlchemy URLs may be postgresql+psycopg://...
    normalized = re.sub(r"^postgresql\+\w+", "postgresql", raw, count=1, flags=re.I)
    normalized = re.sub(r"^postgres\+\w+", "postgres", normalized, count=1, flags=re.I)
    try:
        parsed = urlparse(normalized)
        path = (parsed.path or "").lstrip("/")
        if path:
            return unquote(path.split("/")[0].split("?")[0])
    except Exception:
        pass
    match = re.search(r"/([^/?#]+)(?:\?|#|$)", raw)
    return unquote(match.group(1)) if match else ""


def database_host_from_url(url: str) -> str:
    """Return only the hostname (never credentials)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    normalized = re.sub(r"^postgresql\+\w+", "postgresql", raw, count=1, flags=re.I)
    try:
        parsed = urlparse(normalized)
        return (parsed.hostname or "").strip().lower()
    except Exception:
        return ""


def is_local_db_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    if h in _LOCAL_DB_HOSTS:
        return True
    # Docker Desktop / common local compose aliases
    return h.endswith(".local") or h in {"db", "postgres", "database"}


def resolved_database_url(environ: Mapping[str, str] | None = None) -> str:
    """Read DATABASE_URL without importing Settings (avoids secret logging)."""
    env = _env(environ)
    override = (env.get("DATABASE_URL") or "").strip()
    if override:
        return override
    host = (env.get("DB_HOST") or "localhost").strip()
    port = (env.get("DB_PORT") or "5432").strip()
    name = (env.get("DB_NAME") or "access").strip()
    user = (env.get("DB_USERNAME") or "postgres").strip()
    # Password intentionally omitted from reconstructed diagnostic URLs.
    return f"postgresql+psycopg://{user}@{host}:{port}/{name}"


def pytest_isolated_database_configured(environ: Mapping[str, str] | None = None) -> bool:
    env = _env(environ)
    if env.get(ACCESS_PYTEST_DB_ENV, "").strip() != ISOLATED_TEST_DB:
        return False
    url = resolved_database_url(env)
    name = database_name_from_url(url).lower()
    if name == ISOLATED_TEST_DB:
        return True
    # Marker set but URL not yet rebound — still require name match for safety.
    return False


def assert_pytest_database_isolation(environ: Mapping[str, str] | None = None) -> None:
    """Fail closed before Postgres connections when pytest marker/URL are unsafe."""
    env = _env(environ)
    if not running_under_pytest(env):
        return
    marker = env.get(ACCESS_PYTEST_DB_ENV, "").strip()
    url = (env.get("DATABASE_URL") or "").strip()
    name = database_name_from_url(url).lower() if url else ""

    if marker and marker != ISOLATED_TEST_DB:
        raise EnvIsolationError(
            f"Refusing pytest database access: {ACCESS_PYTEST_DB_ENV} must be "
            f"{ISOLATED_TEST_DB!r} (got a non-test marker). Passwords are never printed."
        )

    if marker == ISOLATED_TEST_DB:
        if name and name != ISOLATED_TEST_DB:
            raise EnvIsolationError(
                "Refusing pytest database access: DATABASE_URL must target "
                f"{ISOLATED_TEST_DB!r} only when {ACCESS_PYTEST_DB_ENV} is set. "
                "Passwords are never printed."
            )
        return

    # No isolated marker: refuse connecting the shared app engine to a real Postgres URL.
    if url and name and name != ISOLATED_TEST_DB and not url.lower().startswith("sqlite"):
        # Soft block is enforced by dispose/refuse engine in conftest; hard error if
        # something still tries to assert isolation for a live Postgres suite.
        raise EnvIsolationError(
            f"Refusing pytest database access: set {ACCESS_PYTEST_DB_ENV}={ISOLATED_TEST_DB} "
            f"and point DATABASE_URL at {ISOLATED_TEST_DB} only. "
            "In-memory SQLite fixtures do not need the shared engine."
        )


def force_disable_supabase_storage_for_pytest(
    settings_obj: object,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Disable Supabase uploads during pytest unless an explicit test allow is set."""
    env = _env(environ)
    if not running_under_pytest(env):
        return
    allow = env.get(ACCESS_PYTEST_ALLOW_SUPABASE_ENV, "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if allow:
        bucket = (getattr(settings_obj, "supabase_storage_bucket", None) or "").strip()
        if not _TESTISH_BUCKET_RE.search(bucket):
            # Fail closed: explicit allow still requires a test-looking bucket name.
            setattr(settings_obj, "supabase_storage_enabled", "false")
            setattr(settings_obj, "supabase_service_role_key", "")
            return
        return
    setattr(settings_obj, "supabase_storage_enabled", "false")
    # Drop service role from in-memory settings so uploads cannot use .env credentials.
    setattr(settings_obj, "supabase_service_role_key", "")


def supabase_mutations_allowed(
    *,
    settings_obj: object,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Whether watermark/media code may upload/delete via Supabase."""
    env = _env(environ)
    app_env = (getattr(settings_obj, "app_env", None) or env.get("APP_ENV") or "").strip().lower()

    if running_under_pytest(env):
        allow = env.get(ACCESS_PYTEST_ALLOW_SUPABASE_ENV, "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if not allow:
            return False
        bucket = (getattr(settings_obj, "supabase_storage_bucket", None) or "").strip()
        return bool(_TESTISH_BUCKET_RE.search(bucket))

    if app_env in ("production", "prod"):
        return True

    # Local/dev: require explicit opt-in OR a clearly non-production bucket name.
    if env.get(ACCESS_ALLOW_SUPABASE_MUTATIONS_ENV, "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return True
    bucket = (getattr(settings_obj, "supabase_storage_bucket", None) or "").strip()
    if _TESTISH_BUCKET_RE.search(bucket):
        return True
    return False


def watermark_startup_recovery_allowed(
    *,
    settings_obj: object,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Gate lifespan stale-watermark recovery.

    Production: allowed.
    Pytest: never auto-run against a shared engine (tests call recovery explicitly).
    Local/dev: only when the DB host is local, or WATERMARK_STARTUP_RECOVERY=1.
    """
    env = _env(environ)
    if running_under_pytest(env):
        return False

    app_env = (getattr(settings_obj, "app_env", None) or env.get("APP_ENV") or "").strip().lower()
    if app_env in ("production", "prod"):
        return True

    if env.get(WATERMARK_STARTUP_RECOVERY_ENV, "").strip().lower() in ("1", "true", "yes"):
        return True

    if app_env not in ("development", "dev", "testing", "test", ""):
        # Unknown APP_ENV → fail closed.
        return False

    url = ""
    try:
        url = str(getattr(settings_obj, "database_url", "") or "")
    except Exception:
        url = resolved_database_url(env)
    host = database_host_from_url(url)
    if not is_local_db_host(host):
        return False
    return True


def refuse_production_like_database_for_pytest(
    *,
    database_url: str,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Raise if a pytest process would bind to a non-test Postgres database."""
    env = _env(environ)
    if not running_under_pytest(env):
        return
    name = database_name_from_url(database_url).lower()
    if not name or name.startswith("sqlite"):
        return
    if name == ISOLATED_TEST_DB and env.get(ACCESS_PYTEST_DB_ENV, "").strip() == ISOLATED_TEST_DB:
        return
    raise EnvIsolationError(
        "Refusing to use a non-isolated PostgreSQL database during pytest. "
        f"Set {ACCESS_PYTEST_DB_ENV}={ISOLATED_TEST_DB} and target that database only. "
        "Passwords are never printed."
    )
