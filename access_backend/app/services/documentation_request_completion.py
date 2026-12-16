"""Admin-confirmed documentation request completion.

Media approval no longer completes a request. An Admin may mark an approved
request completed only after the stored event schedule has ended and required
submitted event media are approved.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.archive import Archive
from app.models.documentation_request import DocumentationRequest
from app.models.media_constants import (
    APPROVAL_PENDING,
    APPROVAL_REJECTED,
    MEDIA_CATEGORY_EVENT,
)
from app.models.media_file import MediaFile
from app.services.documentation_request_fulfillment import (
    _normalize_file_type,
    evaluate_fulfillment,
    parse_required_coverage,
)
from app.services.schedule_conflict import parse_flexible_time, time_range_minutes

logger = logging.getLogger(__name__)

_FALLBACK_TZ = "Asia/Manila"


@dataclass(frozen=True)
class CompletionEligibility:
    eligible: bool
    already_completed: bool
    schedule_ended: bool
    media_ready: bool
    message: str | None

    def as_dict(self) -> dict:
        return {
            "eligible": self.eligible,
            "already_completed": self.already_completed,
            "schedule_ended": self.schedule_ended,
            "media_ready": self.media_ready,
            "message": self.message,
        }


def documentation_request_timezone() -> ZoneInfo:
    """Campus wall-clock timezone used for documentation event schedules."""
    tz_name = (settings.evaluation_daily_timezone or _FALLBACK_TZ).strip() or _FALLBACK_TZ
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, Exception):
        return ZoneInfo(_FALLBACK_TZ)


def _now_in_request_tz(now: datetime | None = None) -> datetime:
    tz = documentation_request_timezone()
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(tz)


def event_schedule_end_at(request: DocumentationRequest) -> datetime | None:
    """Return the stored event end as a timezone-aware campus datetime.

    Uses ``event_date`` plus ``end_time``. When ``end_time`` is missing, the
    existing schedule helper default duration from ``start_time`` is used.
    When both times are missing, the schedule ends at the close of the event date.
    """
    event_date = request.event_date
    if not isinstance(event_date, date):
        return None
    tz = documentation_request_timezone()
    start = parse_flexible_time(request.start_time)
    end = parse_flexible_time(request.end_time)

    if end is not None:
        end_date = event_date
        if start is not None and end <= start:
            end_date = event_date + timedelta(days=1)
        return datetime.combine(end_date, end, tzinfo=tz)

    window = time_range_minutes(start, end)
    if window is not None:
        end_minutes = window[1]
        day_offset, minute_of_day = divmod(end_minutes, 24 * 60)
        hour, minute = divmod(minute_of_day, 60)
        return datetime.combine(
            event_date + timedelta(days=day_offset),
            time(hour, minute),
            tzinfo=tz,
        )

    return datetime.combine(event_date, time(23, 59, 59), tzinfo=tz)


def event_schedule_has_ended(
    request: DocumentationRequest,
    *,
    now: datetime | None = None,
) -> bool:
    end_at = event_schedule_end_at(request)
    if end_at is None:
        return False
    return _now_in_request_tz(now) >= end_at


def _submitted_event_media(db: Session, request_id: int) -> list[MediaFile]:
    archived_ids = select(Archive.media_id)
    return list(
        db.scalars(
            select(MediaFile)
            .where(MediaFile.request_id == request_id)
            .where(MediaFile.media_category == MEDIA_CATEGORY_EVENT)
            .where(~MediaFile.id.in_(archived_ids))
            .where(MediaFile.storage_removed_at.is_(None))
        )
    )


def _required_type_filter(request: DocumentationRequest) -> frozenset[str] | None:
    return parse_required_coverage(request.requirements)


def _media_counts_as_required(media: MediaFile, required: frozenset[str] | None) -> bool:
    if required is None:
        return True
    kind = _normalize_file_type(media.file_type)
    return kind in required


def has_pending_required_media(db: Session, request: DocumentationRequest) -> bool:
    required = _required_type_filter(request)
    for media in _submitted_event_media(db, request.id):
        if (media.approval_status or "").strip().lower() != APPROVAL_PENDING:
            continue
        if _media_counts_as_required(media, required):
            return True
    return False


def has_rejected_required_media(db: Session, request: DocumentationRequest) -> bool:
    """True when any required submitted file is still rejected.

    An approved replacement does not clear a separate rejected required file.
    Legacy ``not_applicable`` rows are left unchanged and do not count as rejected.
    """
    required = _required_type_filter(request)
    for media in _submitted_event_media(db, request.id):
        if (media.approval_status or "").strip().lower() != APPROVAL_REJECTED:
            continue
        if _media_counts_as_required(media, required):
            return True
    return False


def evaluate_completion_eligibility(
    db: Session,
    request: DocumentationRequest,
    *,
    now: datetime | None = None,
) -> CompletionEligibility:
    current = (request.status or "").strip().lower()
    if current == "completed":
        return CompletionEligibility(
            eligible=False,
            already_completed=True,
            schedule_ended=event_schedule_has_ended(request, now=now),
            media_ready=evaluate_fulfillment(db, request).complete,
            message="This request is already completed.",
        )
    if current != "approved":
        return CompletionEligibility(
            eligible=False,
            already_completed=False,
            schedule_ended=event_schedule_has_ended(request, now=now),
            media_ready=False,
            message="Only approved requests can be marked complete.",
        )

    schedule_ended = event_schedule_has_ended(request, now=now)
    fulfillment = evaluate_fulfillment(db, request)
    pending = has_pending_required_media(db, request)
    rejected = has_rejected_required_media(db, request)
    media_ready = fulfillment.complete and not pending and not rejected

    if not schedule_ended:
        return CompletionEligibility(
            eligible=False,
            already_completed=False,
            schedule_ended=False,
            media_ready=media_ready,
            message="The event scheduled date and end time have not passed yet.",
        )
    if pending:
        return CompletionEligibility(
            eligible=False,
            already_completed=False,
            schedule_ended=True,
            media_ready=False,
            message="Required event documentation is still pending Admin approval.",
        )
    if rejected or not fulfillment.complete:
        return CompletionEligibility(
            eligible=False,
            already_completed=False,
            schedule_ended=True,
            media_ready=False,
            message=(
                "Required event documentation includes a rejected file. "
                "Every required submitted file must be Admin-approved before completion."
                if rejected
                else (
                    fulfillment.message
                    or "Required event documentation must be approved before completion."
                )
            ),
        )
    return CompletionEligibility(
        eligible=True,
        already_completed=False,
        schedule_ended=True,
        media_ready=True,
        message=None,
    )


def assert_admin_can_complete(
    db: Session,
    request: DocumentationRequest,
    *,
    now: datetime | None = None,
) -> CompletionEligibility:
    summary = evaluate_completion_eligibility(db, request, now=now)
    if summary.already_completed:
        return summary
    if not summary.eligible:
        raise ValueError(summary.message or "This request cannot be marked complete.")
    return summary


def complete_documentation_request(
    db: Session,
    request_id: int,
    *,
    now: datetime | None = None,
) -> tuple[DocumentationRequest, bool]:
    """Mark an eligible approved request completed.

    Returns ``(row, transitioned)``. ``transitioned`` is True only on the first
    ``approved`` → ``completed`` change. Repeat calls do not notify again.
    """
    from app.crud import documentation_request as req_crud
    from app.crud import event_calendar as event_cal_crud
    from app.services import notification_events as notify_events

    row = db.scalar(
        select(DocumentationRequest)
        .where(DocumentationRequest.id == request_id)
        .with_for_update()
    )
    if row is None:
        raise ValueError("Request not found")

    summary = assert_admin_can_complete(db, row, now=now)
    if summary.already_completed:
        event_cal_crud.sync_calendar_from_request(db, row)
        db.commit()
        db.refresh(row)
        return row, False

    row.status = "completed"
    db.flush()
    event_cal_crud.sync_calendar_from_request(db, row)
    db.commit()
    db.refresh(row)

    try:
        notify_events.notify_documentation_request_status(
            db,
            row.requestor_id,
            row.id,
            row.title,
            "completed",
        )
    except Exception:
        logger.exception(
            "Request %s marked completed but requester notification failed",
            request_id,
        )
    loaded = req_crud.get(db, row.id) or row
    return loaded, True
