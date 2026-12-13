"""Unit tests for local/test environment isolation (no live DB/storage)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.env_isolation import (
    EnvIsolationError,
    ACCESS_PYTEST_DB_ENV,
    ISOLATED_TEST_DB,
    assert_pytest_database_isolation,
    database_host_from_url,
    database_name_from_url,
    force_disable_supabase_storage_for_pytest,
    refuse_production_like_database_for_pytest,
    supabase_mutations_allowed,
    watermark_startup_recovery_allowed,
)


def test_database_name_from_url_strips_userinfo() -> None:
    url = "postgresql+psycopg://user:s3cret@db.example.com:5432/access_prod"
    assert database_name_from_url(url) == "access_prod"
    assert database_host_from_url(url) == "db.example.com"
    # Ensure helpers never echo the password in return values.
    assert "s3cret" not in database_name_from_url(url)
    assert "s3cret" not in database_host_from_url(url)


def test_refuse_production_like_database_for_pytest() -> None:
    env = {ACCESS_PYTEST_DB_ENV: ISOLATED_TEST_DB, "PYTEST_CURRENT_TEST": "t"}
    refuse_production_like_database_for_pytest(
        database_url=f"postgresql+psycopg://u@localhost/{ISOLATED_TEST_DB}",
        environ=env,
    )
    with pytest.raises(EnvIsolationError):
        refuse_production_like_database_for_pytest(
            database_url="postgresql+psycopg://u@localhost/access",
            environ=env,
        )


def test_assert_pytest_database_isolation_wrong_marker() -> None:
    with pytest.raises(EnvIsolationError):
        assert_pytest_database_isolation(
            {
                ACCESS_PYTEST_DB_ENV: "access",
                "PYTEST_CURRENT_TEST": "t",
                "DATABASE_URL": "postgresql+psycopg://u@localhost/access",
            }
        )


def test_force_disable_supabase_for_pytest() -> None:
    settings = SimpleNamespace(
        supabase_storage_enabled="true",
        supabase_service_role_key="role-key-must-not-leak",
        supabase_storage_bucket="access-media",
        app_env="development",
    )
    force_disable_supabase_storage_for_pytest(
        settings,
        environ={"PYTEST_CURRENT_TEST": "t"},
    )
    assert settings.supabase_storage_enabled == "false"
    assert settings.supabase_service_role_key == ""


def test_supabase_mutations_blocked_in_pytest_by_default() -> None:
    settings = SimpleNamespace(
        app_env="development",
        supabase_storage_bucket="access-media",
    )
    assert (
        supabase_mutations_allowed(
            settings_obj=settings,
            environ={"PYTEST_CURRENT_TEST": "t"},
        )
        is False
    )


def test_supabase_mutations_allowed_in_production() -> None:
    settings = SimpleNamespace(
        app_env="production",
        supabase_storage_bucket="access-media",
    )
    assert (
        supabase_mutations_allowed(
            settings_obj=settings,
            environ={},
        )
        is True
    )


def test_supabase_mutations_blocked_for_local_prod_like_bucket() -> None:
    settings = SimpleNamespace(
        app_env="development",
        supabase_storage_bucket="access-media",
    )
    assert (
        supabase_mutations_allowed(
            settings_obj=settings,
            environ={},
        )
        is False
    )


def test_startup_recovery_skipped_under_pytest() -> None:
    settings = SimpleNamespace(
        app_env="development",
        database_url="postgresql+psycopg://u@127.0.0.1/access",
    )
    assert (
        watermark_startup_recovery_allowed(
            settings_obj=settings,
            environ={"PYTEST_CURRENT_TEST": "t"},
        )
        is False
    )


def test_startup_recovery_allowed_production() -> None:
    settings = SimpleNamespace(
        app_env="production",
        database_url="postgresql+psycopg://u@db.example.com/access",
    )
    assert (
        watermark_startup_recovery_allowed(
            settings_obj=settings,
            environ={},
        )
        is True
    )


def test_startup_recovery_blocked_for_remote_dev_env() -> None:
    settings = SimpleNamespace(
        app_env="development",
        database_url="postgresql+psycopg://u@db.example.com/access",
    )
    assert (
        watermark_startup_recovery_allowed(
            settings_obj=settings,
            environ={},
        )
        is False
    )


def test_startup_recovery_allowed_local_dev() -> None:
    settings = SimpleNamespace(
        app_env="development",
        database_url="postgresql+psycopg://u@127.0.0.1/access",
    )
    assert (
        watermark_startup_recovery_allowed(
            settings_obj=settings,
            environ={},
        )
        is True
    )
