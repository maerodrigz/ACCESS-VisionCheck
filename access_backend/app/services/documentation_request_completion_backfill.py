"""One-time backfill / calendar repair for documentation request completion.

Does not approve legacy ``not_applicable`` media. Dry-run reports candidates without
mutating the database. Apply uses ``maybe_auto_complete_documentation_request`` so
notifications fire only on a real ``approved`` → ``completed`` transition.

Calendar repair is separate: completed requests whose calendar row is missing or
not ``completed`` are synced without notifying.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.documentation_request import DocumentationRequest
from app.services.documentation_request_auto_complete import (
    maybe_auto_complete_documentation_request,
)
from app.services.documentation_request_fulfillment import evaluate_fulfillment


class ProductionMutationRefused(RuntimeError):
    """Raised when an apply path is attempted under APP_ENV=production."""


def assert_non_production_apply(*, dry_run: bool, action: str) -> None:
    """Refuse mutating apply when production; dry-run always allowed."""
    if dry_run:
        return
    from app.config import settings

    if settings.is_production:
        raise ProductionMutationRefused(
            f"Refusing to apply {action} when APP_ENV=production. "
            "Dry-run is allowed; use a non-production env to apply."
        )


@dataclass(frozen=True)
class BackfillCandidate:
    request_id: int
    title: str
    status: str
    fulfillment_complete: bool
    eligible_count: int
    calendar_status: str | None
    calendar_needs_sync: bool
    would_complete: bool
    would_notify: bool
    skip_reason: str | None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class BackfillReport:
    dry_run: bool
    scanned: int
    eligible: int
    completed: int
    skipped: int
    calendar_repaired: int
    notified: int
    candidates: tuple[BackfillCandidate, ...]

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "scanned": self.scanned,
            "eligible": self.eligible,
            "completed": self.completed,
            "skipped": self.skipped,
            "calendar_repaired": self.calendar_repaired,
            "notified": self.notified,
            "candidates": [c.as_dict() for c in self.candidates],
        }


def _calendar_status_for_request(db: Session, request_id: int) -> str | None:
    from app.crud import event_calendar as event_cal_crud

    event = event_cal_crud.get_event_for_request(db, request_id)
    if event is None:
        return None
    return (event.status or "").strip().lower() or None


def inspect_approved_request(db: Session, row: DocumentationRequest) -> BackfillCandidate:
    """Classify one approved request for backfill eligibility (read-only)."""
    status = (row.status or "").strip().lower()
    title = (row.title or "").strip() or f"Request #{row.id}"
    cal_status = _calendar_status_for_request(db, row.id)
    summary = evaluate_fulfillment(db, row)
    cal_needs = bool(summary.complete) and cal_status != "completed"

    if status != "approved":
        return BackfillCandidate(
            request_id=row.id,
            title=title,
            status=status,
            fulfillment_complete=summary.complete,
            eligible_count=summary.eligible_count,
            calendar_status=cal_status,
            calendar_needs_sync=False,
            would_complete=False,
            would_notify=False,
            skip_reason=f"status is {status!r}, not approved",
        )

    if not summary.complete:
        return BackfillCandidate(
            request_id=row.id,
            title=title,
            status=status,
            fulfillment_complete=False,
            eligible_count=summary.eligible_count,
            calendar_status=cal_status,
            calendar_needs_sync=False,
            would_complete=False,
            would_notify=False,
            skip_reason=summary.message
            or "Required approved event media is incomplete (legacy not_applicable does not count).",
        )

    return BackfillCandidate(
        request_id=row.id,
        title=title,
        status=status,
        fulfillment_complete=True,
        eligible_count=summary.eligible_count,
        calendar_status=cal_status,
        calendar_needs_sync=cal_needs,
        would_complete=True,
        would_notify=True,
        skip_reason=None,
    )


def list_approved_requests(db: Session) -> list[DocumentationRequest]:
    return list(
        db.scalars(
            select(DocumentationRequest).where(
                func.lower(DocumentationRequest.status) == "approved"
            )
        )
    )


def plan_completion_backfill(db: Session) -> list[BackfillCandidate]:
    """Dry-run plan: every approved request with eligibility metadata."""
    return [inspect_approved_request(db, row) for row in list_approved_requests(db)]


@dataclass(frozen=True)
class CalendarRepairCandidate:
    request_id: int
    title: str
    request_status: str
    calendar_id: int | None
    calendar_status: str | None
    would_repair: bool
    skip_reason: str | None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CalendarRepairReport:
    dry_run: bool
    scanned: int
    eligible: int
    repaired: int
    skipped: int
    notified: int
    candidates: tuple[CalendarRepairCandidate, ...]

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "scanned": self.scanned,
            "eligible": self.eligible,
            "repaired": self.repaired,
            "skipped": self.skipped,
            "notified": self.notified,
            "candidates": [c.as_dict() for c in self.candidates],
        }


def list_completed_requests(db: Session) -> list[DocumentationRequest]:
    return list(
        db.scalars(
            select(DocumentationRequest).where(
                func.lower(DocumentationRequest.status) == "completed"
            )
        )
    )


def inspect_calendar_repair(db: Session, row: DocumentationRequest) -> CalendarRepairCandidate:
    """Classify one completed request for calendar repair (read-only)."""
    from app.crud import event_calendar as event_cal_crud

    status = (row.status or "").strip().lower()
    title = (row.title or "").strip() or f"Request #{row.id}"
    event = event_cal_crud.get_event_for_request(db, row.id)
    cal_id = event.id if event is not None else None
    cal_status = (event.status or "").strip().lower() if event is not None else None

    if status != "completed":
        return CalendarRepairCandidate(
            request_id=row.id,
            title=title,
            request_status=status,
            calendar_id=cal_id,
            calendar_status=cal_status,
            would_repair=False,
            skip_reason=f"status is {status!r}, not completed",
        )
    if cal_status == "completed":
        return CalendarRepairCandidate(
            request_id=row.id,
            title=title,
            request_status=status,
            calendar_id=cal_id,
            calendar_status=cal_status,
            would_repair=False,
            skip_reason="calendar already completed",
        )
    return CalendarRepairCandidate(
        request_id=row.id,
        title=title,
        request_status=status,
        calendar_id=cal_id,
        calendar_status=cal_status,
        would_repair=True,
        skip_reason=None,
    )


def plan_calendar_repair(db: Session) -> list[CalendarRepairCandidate]:
    """Dry-run plan: completed requests whose calendar is missing or not completed."""
    return [inspect_calendar_repair(db, row) for row in list_completed_requests(db)]


def repair_completed_calendar_if_needed(db: Session, request_id: int) -> bool:
    """If request is already completed but calendar is not, sync without notifying.

    Returns True when a calendar row was updated to completed.
    Does not send notifications.
    """
    from app.crud import documentation_request as req_crud
    from app.crud import event_calendar as event_cal_crud

    row = req_crud.get(db, request_id)
    if row is None:
        return False
    if (row.status or "").strip().lower() != "completed":
        return False
    before = _calendar_status_for_request(db, request_id)
    if before == "completed":
        return False
    event_cal_crud.sync_calendar_from_request(db, row)
    db.commit()
    after = _calendar_status_for_request(db, request_id)
    return after == "completed"


def run_calendar_repair(db: Session, *, dry_run: bool = True) -> CalendarRepairReport:
    """Plan or apply calendar sync for completed requests (no notifications)."""
    assert_non_production_apply(dry_run=dry_run, action="calendar repair")
    candidates = plan_calendar_repair(db)
    eligible = [c for c in candidates if c.would_repair]
    skipped = [c for c in candidates if not c.would_repair]

    if dry_run:
        return CalendarRepairReport(
            dry_run=True,
            scanned=len(candidates),
            eligible=len(eligible),
            repaired=0,
            skipped=len(skipped),
            notified=0,
            candidates=tuple(candidates),
        )

    repaired = 0
    for cand in eligible:
        if repair_completed_calendar_if_needed(db, cand.request_id):
            repaired += 1

    return CalendarRepairReport(
        dry_run=False,
        scanned=len(candidates),
        eligible=len(eligible),
        repaired=repaired,
        skipped=len(skipped),
        notified=0,
        candidates=tuple(candidates),
    )


def format_calendar_repair_report(report: CalendarRepairReport) -> str:
    lines = [
        f"Completed-request calendar repair ({'DRY-RUN' if report.dry_run else 'APPLY'})",
        f"  scanned:   {report.scanned}",
        f"  eligible:  {report.eligible}",
        f"  repaired:  {report.repaired}",
        f"  skipped:   {report.skipped}",
        f"  notified:  {report.notified} (always 0; repair never notifies)",
        "",
    ]
    if report.eligible:
        lines.append("Eligible (would repair / repaired):")
        for c in report.candidates:
            if not c.would_repair:
                continue
            lines.append(
                f"  #{c.request_id} {c.title!r} "
                f"calendar_id={c.calendar_id or 'none'} "
                f"calendar_status={c.calendar_status or 'none'}"
            )
        lines.append("")
    if report.skipped:
        lines.append("Skipped:")
        for c in report.candidates:
            if c.would_repair:
                continue
            lines.append(f"  #{c.request_id} {c.title!r}: {c.skip_reason}")
    return "\n".join(lines).rstrip() + "\n"


def run_completion_backfill(db: Session, *, dry_run: bool = True) -> BackfillReport:
    """Plan or apply backfill for fulfilled approved requests.

    ``dry_run=True`` (default) never mutates. Apply is idempotent: re-running
    completes nothing already completed and does not re-notify.
    Refused when ``APP_ENV=production`` and ``dry_run=False``.
    """
    assert_non_production_apply(dry_run=dry_run, action="documentation completion backfill")
    candidates = plan_completion_backfill(db)
    eligible = [c for c in candidates if c.would_complete]
    skipped = [c for c in candidates if not c.would_complete]

    if dry_run:
        return BackfillReport(
            dry_run=True,
            scanned=len(candidates),
            eligible=len(eligible),
            completed=0,
            skipped=len(skipped),
            calendar_repaired=0,
            notified=0,
            candidates=tuple(candidates),
        )

    completed = 0
    notified = 0
    for cand in eligible:
        transitioned = maybe_auto_complete_documentation_request(db, cand.request_id)
        if transitioned:
            completed += 1
            notified += 1

    return BackfillReport(
        dry_run=False,
        scanned=len(candidates),
        eligible=len(eligible),
        completed=completed,
        skipped=len(skipped),
        calendar_repaired=0,
        notified=notified,
        candidates=tuple(candidates),
    )


def format_backfill_report(report: BackfillReport) -> str:
    lines = [
        f"Documentation completion backfill ({'DRY-RUN' if report.dry_run else 'APPLY'})",
        f"  scanned:    {report.scanned}",
        f"  eligible:   {report.eligible}",
        f"  completed:  {report.completed}",
        f"  skipped:    {report.skipped}",
        f"  notified:   {report.notified}",
        "",
    ]
    if report.eligible:
        lines.append("Eligible (would complete / completed):")
        for c in report.candidates:
            if not c.would_complete:
                continue
            lines.append(
                f"  #{c.request_id} {c.title!r} "
                f"eligible_media={c.eligible_count} calendar={c.calendar_status or 'none'} "
                f"notify={c.would_notify}"
            )
        lines.append("")
    if report.skipped:
        lines.append("Skipped:")
        for c in report.candidates:
            if c.would_complete:
                continue
            lines.append(f"  #{c.request_id} {c.title!r}: {c.skip_reason}")
    return "\n".join(lines).rstrip() + "\n"
