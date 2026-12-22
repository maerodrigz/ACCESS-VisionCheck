"""Local development must not force SSL against local PostgreSQL."""

from __future__ import annotations

from app.config import Settings

_STRONG = "pytest-access-visioncheck-jwt-secret-do-not-use-in-prod-01"


def _settings(**kwargs) -> Settings:
    payload = {
        "_env_file": None,
        "JWT_SECRET": _STRONG,
        "APP_ENV": "development",
        "DB_HOST": "localhost",
        "DB_NAME": "postgres",
    }
    payload.update(kwargs)
    if str(payload.get("APP_ENV") or "").lower() in {"production", "prod"}:
        payload.setdefault("AUTH_LOCKOUT_ENABLED", True)
        payload.setdefault("SMS_PROVIDER", "textbee")
        payload.setdefault("EMAIL_ENABLED", True)
        payload.setdefault("DB_PASSWORD", "strong-db-password")
        payload.setdefault("CORS_ORIGINS", "https://admin.example.com")
        payload.setdefault("ALLOWED_HOSTS", "api.example.com,127.0.0.1")
    return Settings(**payload)


def test_local_development_disables_ssl_for_localhost() -> None:
    settings = _settings()
    assert settings.database_sslmode() == "disable"
    assert "sslmode=disable" in settings.database_url
    assert "sslmode=require" not in settings.database_url


def test_production_keeps_ssl_required_even_on_localhost() -> None:
    settings = _settings(APP_ENV="production", DB_PASSWORD="strong-db-password")
    assert settings.database_sslmode() == "require"
    assert "sslmode=require" in settings.database_url


def test_remote_development_host_still_requires_ssl() -> None:
    settings = _settings(DB_HOST="db.example.supabase.co")
    assert settings.database_sslmode() == "require"
    assert "sslmode=require" in settings.database_url


def test_local_database_url_override_disables_ssl_in_development() -> None:
    settings = _settings(
        DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:5432/postgres?sslmode=require"
    )
    assert "sslmode=disable" in settings.database_url
    assert "sslmode=require" not in settings.database_url


def test_production_database_url_override_keeps_ssl_required() -> None:
    settings = _settings(
        APP_ENV="production",
        DB_PASSWORD="strong-db-password",
        DATABASE_URL="postgresql+psycopg://access_app@127.0.0.1:5432/access_visioncheck",
    )
    assert "sslmode=require" in settings.database_url
