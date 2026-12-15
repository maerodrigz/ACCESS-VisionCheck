"""Fulfillment checks for documentation request completion.

Eligible media must be event documentation with approval_status=approved.
Pending, rejected, and legacy not_applicable rows do not count (legacy rows
are left unchanged; admins must approve them explicitly if they should count).
Event date and assignment acceptance do not affect fulfillment.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.archive import Archive
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_APPROVED,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile

COVERAGE_PHOTO = "photo"
COVERAGE_VIDEO = "video"
_VALID_TYPES = frozenset({COVERAGE_PHOTO, COVERAGE_VIDEO})

_COVERAGE_NEEDED_RE = re.compile(
    r"coverage\s+needed\s*:\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)
_SPECIAL_INSTRUCTIONS_RE = re.compile(
    r"special\s+instructions?\s*:",
    re.IGNORECASE,
)
_PHOTO_RE = re.compile(r"\bphotos?\b", re.IGNORECASE)
_VIDEO_RE = re.compile(r"\bvideos?\b", re.IGNORECASE)


@dataclass(frozen=True)
class FulfillmentSummary:
    """Result of evaluating whether a request's documentation is fulfilled."""

    required_types: tuple[str, ...]
    fallback_any: bool
    present_types: tuple[str, ...]
    missing_types: tuple[str, ...]
    eligible_count: int
    complete: bool
    message: str | None

    def as_dict(self) -> dict:
        return {
            "required_types": list(self.required_types),
            "fallback_any": self.fallback_any,
            "present_types": list(self.present_types),
            "missing_types": list(self.missing_types),
            "eligible_count": self.eligible_count,
            "complete": self.complete,
            "message": self.message,
        }


def parse_required_coverage(requirements: str | None) -> frozenset[str] | None:
    """Parse Photo/Video coverage from free-text requirements.

    Returns a frozenset of ``photo`` / ``video`` when a Coverage needed line
    is present and at least one type is recognized.

    Returns ``None`` for empty or unparseable text so callers apply the
    legacy fallback (at least one eligible media item of any type).

    Special instructions are ignored and never create media requirements.
    """
    if requirements is None:
        return None
    text = str(requirements).strip()
    if not text:
        return None

    special = _SPECIAL_INSTRUCTIONS_RE.search(text)
    if special is not None:
        text = text[: special.start()]

    match = _COVERAGE_NEEDED_RE.search(text)
    if match is None:
        return None

    coverage_part = match.group(1).splitlines()[0].strip()
    if not coverage_part:
        return None

    needed: set[str] = set()
    if _PHOTO_RE.search(coverage_part):
        needed.add(COVERAGE_PHOTO)
    if _VIDEO_RE.search(coverage_part):
        needed.add(COVERAGE_VIDEO)

    if not needed:
        return None
    return frozenset(needed)


def _normalize_file_type(file_type: str | None) -> str | None:
    raw = (file_type or "").strip().lower()
    if raw in ("photo", "image", "images", "photos"):
        return COVERAGE_PHOTO
    if raw in ("video", "videos"):
        return COVERAGE_VIDEO
    return None


def list_eligible_event_media(db: Session, request_id: int) -> list[MediaFile]:
    """Event documentation media that counts toward fulfillment (approved only)."""
    archived_ids = select(Archive.media_id)
    rows = list(
        db.scalars(
            select(MediaFile)
            .where(MediaFile.request_id == request_id)
            .where(MediaFile.media_category == MEDIA_CATEGORY_EVENT)
            .where(MediaFile.approval_status == APPROVAL_APPROVED)
            .where(~MediaFile.id.in_(archived_ids))
            .where(MediaFile.storage_removed_at.is_(None))
            .order_by(MediaFile.uploaded_at.desc())
        )
    )
    return rows


def _present_types(media_rows: Iterable[MediaFile]) -> frozenset[str]:
    present: set[str] = set()
    for row in media_rows:
        kind = _normalize_file_type(row.file_type)
        if kind in _VALID_TYPES:
            present.add(kind)
    return frozenset(present)


def _missing_message(*, fallback_any: bool, missing: Iterable[str]) -> str:
    if fallback_any:
        return (
            "At least one eligible event documentation submission is required "
            "before marking completed."
        )
    missing_set = {m for m in missing if m in _VALID_TYPES}
    if missing_set == {COVERAGE_PHOTO, COVERAGE_VIDEO}:
        return "Missing required photo and video submissions."
    if missing_set == {COVERAGE_PHOTO}:
        return "Missing required photo submission."
    if missing_set == {COVERAGE_VIDEO}:
        return "Missing required video submission."
    return "Required documentation submissions are incomplete."


def evaluate_fulfillment(
    db: Session,
    request: DocumentationRequest,
) -> FulfillmentSummary:
    """Evaluate whether eligible media fulfill the request's coverage needs."""
    parsed = parse_required_coverage(request.requirements)
    eligible = list_eligible_event_media(db, request.id)
    present = _present_types(eligible)
    eligible_count = len(eligible)

    if parsed is None:
        complete = eligible_count > 0
        message = None if complete else _missing_message(fallback_any=True, missing=())
        return FulfillmentSummary(
            required_types=(),
            fallback_any=True,
            present_types=tuple(sorted(present)),
            missing_types=(),
            eligible_count=eligible_count,
            complete=complete,
            message=message,
        )

    required = tuple(sorted(parsed))
    missing = tuple(sorted(parsed - present))
    complete = not missing
    message = (
        None
        if complete
        else _missing_message(fallback_any=False, missing=missing)
    )
    return FulfillmentSummary(
        required_types=required,
        fallback_any=False,
        present_types=tuple(sorted(present & parsed)),
        missing_types=missing,
        eligible_count=eligible_count,
        complete=complete,
        message=message,
    )


def assert_can_mark_completed(db: Session, request: DocumentationRequest) -> FulfillmentSummary:
    """Raise ``ValueError`` with a clear message when completion is not allowed."""
    current = (request.status or "").strip().lower()
    if current != "approved":
        raise ValueError("Only approved requests can be marked completed.")
    summary = evaluate_fulfillment(db, request)
    if not summary.complete:
        raise ValueError(
            summary.message
            or "Required documentation submissions are incomplete."
        )
    return summary
