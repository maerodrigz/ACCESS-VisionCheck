"""
Migration: watermark_feature

Adds watermark logo library, global settings, per-request selections,
and media_files derivative URL/status columns.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

MIGRATION_ID = "watermark_feature"


def upgrade_watermark_feature(engine: Engine) -> dict[str, Any]:
    created: list[str] = []
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS watermark_logos (
                    id SERIAL PRIMARY KEY,
                    slug VARCHAR(80) NOT NULL UNIQUE,
                    display_name VARCHAR(120) NOT NULL,
                    file_url TEXT NOT NULL,
                    kind VARCHAR(30) NOT NULL DEFAULT 'organization',
                    is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
                    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ,
                    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL
                )
                """
            )
        )
        created.append("watermark_logos")
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_watermark_logos_slug ON watermark_logos (slug)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_watermark_logos_enabled ON watermark_logos (is_enabled)"
            )
        )

        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS watermark_settings (
                    id INTEGER PRIMARY KEY DEFAULT 1,
                    enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    placement VARCHAR(30) NOT NULL DEFAULT 'bottom_right',
                    logo_diameter_px INTEGER NOT NULL DEFAULT 96,
                    spacing_px INTEGER NOT NULL DEFAULT 12,
                    margin_px INTEGER NOT NULL DEFAULT 24,
                    opacity DOUBLE PRECISION NOT NULL DEFAULT 0.92,
                    show_circle_border BOOLEAN NOT NULL DEFAULT TRUE,
                    circle_background BOOLEAN NOT NULL DEFAULT TRUE,
                    updated_at TIMESTAMPTZ,
                    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL
                )
                """
            )
        )
        created.append("watermark_settings")
        conn.execute(
            text(
                """
                INSERT INTO watermark_settings (id)
                SELECT 1
                WHERE NOT EXISTS (SELECT 1 FROM watermark_settings WHERE id = 1)
                """
            )
        )

        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS documentation_request_watermark_logos (
                    id SERIAL PRIMARY KEY,
                    request_id INTEGER NOT NULL REFERENCES documentation_requests(id) ON DELETE CASCADE,
                    logo_id INTEGER NOT NULL REFERENCES watermark_logos(id) ON DELETE RESTRICT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    CONSTRAINT uq_request_watermark_logo UNIQUE (request_id, logo_id)
                )
                """
            )
        )
        created.append("documentation_request_watermark_logos")
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_dr_wm_logos_request "
                "ON documentation_request_watermark_logos (request_id)"
            )
        )

        for stmt in (
            "ALTER TABLE media_files ADD COLUMN IF NOT EXISTS watermarked_file_url TEXT",
            "ALTER TABLE media_files ADD COLUMN IF NOT EXISTS watermark_status VARCHAR(20)",
            "ALTER TABLE media_files ADD COLUMN IF NOT EXISTS watermark_config_snapshot TEXT",
        ):
            conn.execute(text(stmt))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_media_files_watermark_status "
                "ON media_files (watermark_status)"
            )
        )
        created.append("media_files.watermark_*")

    return {"migration": MIGRATION_ID, "created": created}
