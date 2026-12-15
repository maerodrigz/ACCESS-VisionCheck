"""Idempotent auto-completion when approved media fulfills a documentation request."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.services.documentation_request_fulfillment import evaluate_fulfillment

logger = logging.getLogger(__name__)


def maybe_auto_complete_documentation_request(
    db: Session,
    request_id: int | None,
) -> bool:
    """Mark an approved request completed when fulfillment is satisfied.

    Returns True only when this call transitions ``approved`` → ``completed``.
    Already-completed requests, incomplete fulfillment, and missing IDs are no-ops.
    Does not invent status values; uses existing ``completed`` request status and
    calendar sync (which sets event status to ``completed``).
    """
    if request_id is None:
        return False

    from app.crud import documentation_request as req_crud
    from app.crud import event_calendar as event_cal_crud
    from app.services import notification_events as notify_events

    row = req_crud.get(db, request_id)
    if row is None:
        return False

    current = (row.status or "").strip().lower()
    if current == "completed":
        return False
    if current != "approved":
        return False

    summary = evaluate_fulfillment(db, row)
    if not summary.complete:
        return False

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
            "Request %s auto-completed but requester notification failed",
            request_id,
        )

    return True
