"""Admin AI detection review workflow — history, notifications, ranking effects."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.crud import evaluation as eval_crud
from app.models.ai_detection_result import AiDetectionResult
from app.models.ai_review_history import AiReviewHistory
from app.models.media_file import MediaFile

# Statuses that count as admin-confirmed decisions (not auto-detection).
CONFIRMED_AI_STATUSES = frozenset(
    {"confirmed_ai_generated", "verified_ai_generated", "rejected"}
)
VERIFIED_HUMAN_STATUSES = frozenset({"verified_human", "accepted_with_warning"})

NOTIFICATION_MESSAGES: dict[str, tuple[str, str]] = {
    "pending_review": (
        "Media under AI review",
        "Your uploaded media is under AI review. Please wait for admin verification.",
    ),
    "needs_further_review": (
        "Media needs further review",
        "Your uploaded media requires additional admin review. Please wait for verification.",
    ),
    "verified_human": (
        "Media review complete",
        "Your media review is complete. Your evaluation score and feedback are now available.",
    ),
    "confirmed_ai_generated": (
        "Media review complete",
        "Your media review is complete. This submission is not eligible for quality scoring.",
    ),
    "verified_ai_generated": (
        "AI-generated media confirmed",
        "Your uploaded media was confirmed as AI-generated after admin review. See admin remarks.",
    ),
    "accepted_with_warning": (
        "Media accepted with warning",
        "Your uploaded media was accepted with a warning after manual review. See admin remarks.",
    ),
    "reupload_requested": (
        "Re-upload requested",
        "An administrator requested that you upload a new media file.",
    ),
    "rejected": (
        "Media rejected after AI review",
        "Your uploaded media was rejected after AI review. Please check the admin remarks.",
    ),
}


def _confidence_score(row: AiDetectionResult) -> float:
    result = (row.detection_result or "").lower()
    is_ai = "ai" in result or "generated" in result
    return row.ai_probability if is_ai else (1.0 - row.ai_probability)


def _is_reviewed_status(status: str) -> bool:
    return status not in ("pending_review", "needs_further_review")


def _award_pending_evaluation_xp(db: Session, media_id: int, member_id: int) -> int:
    """Release XP held while an integrity-flagged evaluation awaited admin review."""
    from app.services.chain_xp_award import apply_chain_xp_award

    ev = eval_crud.get_for_media(db, media_id)
    if not ev or not ev.criteria_json:
        return 0
    try:
        data = json.loads(ev.criteria_json)
    except json.JSONDecodeError:
        return 0
    if not data.get("xp_pending"):
        return 0
    if data.get("xp_awarded_at_review"):
        return 0

    points = int(data.get("xp_points_preview") or 0)
    if points <= 0:
        legacy = data.get("legacy") if isinstance(data.get("legacy"), dict) else {}
        points = max(0, int(round(float(legacy.get("overall_score", 0)) * 100)))
    if points <= 0:
        data["xp_pending"] = False
        ev.criteria_json = json.dumps(data)
        return 0

    awarded = apply_chain_xp_award(db, media_id=media_id, member_id=member_id, points=points)
    if awarded == 0:
        data["xp_pending"] = False
        ev.criteria_json = json.dumps(data)
    return awarded


def apply_ai_review(
    db: Session,
    row: AiDetectionResult,
    *,
    review_status: str | None = None,
    admin_remarks: str | None = None,
    reviewed_by: int | None = None,
) -> AiDetectionResult:
    from app.crud.submission_chain import (
        ReplacementUploadError,
        on_active_replacement_review_outcome,
        on_admin_reupload_requested,
    )
    from app.services.chain_xp_award import mark_chain_xp_locked_if_paid

    previous = row.review_status
    if review_status is not None:
        row.review_status = review_status
    if admin_remarks is not None:
        row.admin_remarks = admin_remarks
    if review_status is not None:
        row.reviewed_by_admin = _is_reviewed_status(review_status)
        row.reviewed_by = reviewed_by
        row.reviewed_at = datetime.now(timezone.utc)

    media = row.media
    member_id = media.uploaded_by if media else None

    if review_status is not None and review_status != previous:
        history = AiReviewHistory(
            ai_detection_id=row.id,
            media_id=row.media_id,
            member_id=member_id,
            ai_result=row.detection_result,
            confidence_score=round(_confidence_score(row), 3),
            previous_status=previous,
            new_status=review_status,
            admin_remarks=row.admin_remarks,
            reviewed_by=reviewed_by,
            reviewed_at=datetime.now(timezone.utc),
        )
        db.add(history)

        if review_status == "reupload_requested" and row.media_id:
            mark_chain_xp_locked_if_paid(db, row.media_id)
            on_admin_reupload_requested(db, media_id=row.media_id, member_id=member_id)
        elif row.media_id:
            on_active_replacement_review_outcome(
                db,
                media_id=row.media_id,
                review_status=review_status,
                actor_user_id=reviewed_by,
            )

        if review_status in CONFIRMED_AI_STATUSES and row.media_id and reviewed_by:
            from app.crud import archive as archive_crud

            archive_crud.create_if_not_exists(db, row.media_id, reviewed_by)

        # Resolve outstanding admin integrity alerts for this media (mark read; keep history).
        # Runs for any terminal or in-progress admin decision that leaves pending status.
        if row.media_id and _is_reviewed_status(review_status):
            from app.crud import notification as notification_crud

            notification_crud.mark_media_integrity_alerts_resolved(db, row.media_id)

        if member_id:
            from app.services import notification_events as notify_events

            title, message = NOTIFICATION_MESSAGES.get(
                review_status,
                ("AI review updated", f"Your media review status is now: {review_status.replace('_', ' ')}."),
            )
            if row.admin_remarks:
                message = f"{message} Remarks: {row.admin_remarks[:200]}"
            if review_status in VERIFIED_HUMAN_STATUSES:
                from app.crud import user as user_crud
                from app.services.member_score_release import release_member_evaluation_scores

                member = user_crud.get_by_id(db, member_id)
                first = None
                if member and member.fullname:
                    first = member.fullname.split()[0]
                release_member_evaluation_scores(
                    db,
                    row.media_id,
                    member_first_name=first,
                )
                awarded = _award_pending_evaluation_xp(db, row.media_id, member_id)
                if awarded > 0:
                    message = f"{message} +{awarded} XP applied to your total."
            priority = "high" if review_status in ("rejected", "confirmed_ai_generated", "verified_ai_generated") else "normal"
            notify_events.notify_user(
                db,
                member_id,
                title=title,
                message=message,
                category="ai_detection",
                priority=priority,
                action_type="view_result",
                action_ref_id=row.media_id,
            )

        if member_id:
            from app.crud import user as user_crud

            user = user_crud.get_by_id(db, member_id)
            if user:
                user_crud.recalculate_skill_level(db, user)

    db.commit()
    db.refresh(row)
    return row


def list_review_history(db: Session, ai_id: int) -> list[AiReviewHistory]:
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload

    return list(
        db.scalars(
            select(AiReviewHistory)
            .options(joinedload(AiReviewHistory.reviewer))
            .where(AiReviewHistory.ai_detection_id == ai_id)
            .order_by(AiReviewHistory.reviewed_at.desc())
        )
    )


def history_to_json(h: AiReviewHistory, reviewer_name: str | None = None) -> dict:
    return {
        "id": h.id,
        "media_id": h.media_id,
        "member_id": h.member_id,
        "ai_result": h.ai_result,
        "confidence_score": h.confidence_score,
        "previous_status": h.previous_status,
        "new_status": h.new_status,
        "admin_remarks": h.admin_remarks,
        "reviewed_by": h.reviewed_by,
        "reviewed_by_name": reviewer_name,
        "reviewed_at": h.reviewed_at.isoformat() if h.reviewed_at else None,
    }


# PROBE low risk: persisted review_status string (VARCHAR, no migration). Not human verification.
PROBE_LOW_RISK_REVIEW_STATUS = "automated_low_ai_risk"
# High / ai_generated: auto-classified as AI Detected (no admin wait). Reuses the same
# VARCHAR used for admin-confirmed AI; automated rows keep reviewed_by_admin=False.
AUTOMATED_AI_DETECTED_REVIEW_STATUS = "confirmed_ai_generated"


def _is_probe_ai_detection(ai_detection: dict | None) -> bool:
    if not ai_detection:
        return False
    return str(ai_detection.get("detector_backend", "")).strip().lower() == "probe"


def _is_waverep_ai_detection(ai_detection: dict | None) -> bool:
    if not ai_detection:
        return False
    return str(ai_detection.get("detector_backend", "")).strip().lower() == "waverep_g4"


def _is_high_ai_detection(detection_result: str, ai_detection: dict | None) -> bool:
    """True when existing detector thresholds already classify as AI-generated / high risk."""
    label = (detection_result or "").strip().lower()
    risk = str((ai_detection or {}).get("risk_level", "")).strip().lower()
    if risk == "high":
        return True
    return label in ("ai_generated", "ai") or "generated" in label


def initial_review_status(
    detection_result: str,
    ai_probability: float,
    *,
    ai_detection: dict | None = None,
) -> str:
    """Set fair initial status after automated scan.

    High AI / ai_generated auto-classifies as AI Detected (confirmed_ai_generated).
    Suspicious / inconclusive stays needs_further_review for admin verification.
    Low AI auto-clears without inventing new probability thresholds.
    """
    from app.services.ai_authenticity_detector import SUSPICIOUS_THRESHOLD

    if _is_waverep_ai_detection(ai_detection):
        if ai_detection.get("waverep_analysis_unavailable") or ai_detection.get("requires_review") is True:
            if _is_high_ai_detection(detection_result, ai_detection):
                return AUTOMATED_AI_DETECTED_REVIEW_STATUS
            return "needs_further_review"
        return PROBE_LOW_RISK_REVIEW_STATUS

    if _is_probe_ai_detection(ai_detection):
        if ai_detection.get("requires_review") is True:
            if _is_high_ai_detection(detection_result, ai_detection):
                return AUTOMATED_AI_DETECTED_REVIEW_STATUS
            return "needs_further_review"
        return PROBE_LOW_RISK_REVIEW_STATUS

    label = (detection_result or "").lower()
    if label == "suspicious":
        return "needs_further_review"
    if _is_high_ai_detection(detection_result, ai_detection):
        return AUTOMATED_AI_DETECTED_REVIEW_STATUS
    # Human/authentic scans below the suspicious threshold auto-clear — same bar as the member app.
    if ai_probability >= SUSPICIOUS_THRESHOLD:
        return "needs_further_review"
    return "verified_human"
