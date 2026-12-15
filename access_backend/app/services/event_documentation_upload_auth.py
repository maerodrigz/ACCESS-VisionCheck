"""Authorize member event-documentation uploads (assignment ownership + role)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.crud import assignment as assignment_crud
from app.crud import documentation_request as request_crud
from app.models.assignment_constants import ACCEPTED, DECLINED, IN_PROGRESS, PENDING_ACCEPTANCE
from app.models.enums import RoleName
from app.models.request_assignment import RequestAssignment
from app.models.user import User

# Member may upload only while the assignment is actively accepted.
MEMBER_UPLOAD_ASSIGNMENT_STATUSES = frozenset({ACCEPTED, IN_PROGRESS})

ROLE_PHOTOGRAPHER = "photographer"
ROLE_VIDEOGRAPHER = "videographer"


class EventDocUploadAuthError(Exception):
    def __init__(self, status_code: int, detail: str | dict):
        self.status_code = status_code
        self.detail = detail
        super().__init__(str(detail))


def _role_name(user: User) -> str:
    role = getattr(user, "role", None)
    return getattr(role, "role_name", "") or ""


def _normalize_task_role(task_role: str | None) -> str:
    return (task_role or "").strip().lower()


def assert_event_documentation_upload_authorized(
    db: Session,
    *,
    user: User,
    request_id: int,
    is_video: bool,
) -> RequestAssignment | None:
    """Authorize linking an upload to ``request_id``.

    Admins may upload for Media Library corrections, including after the request is
    ``completed``. New event files still start as ``approval_status=pending`` and
    must be admin-approved; completion is not reopened by late uploads.

    Members must own an accepted/in-progress assignment on an ``approved`` request;
    file type must match role. Completed requests reject member uploads.

    Returns the authorizing assignment for members, or ``None`` for admins.
    """
    req = request_crud.get(db, request_id)
    if req is None:
        raise EventDocUploadAuthError(
            404,
            {"code": "request_not_found", "message": "Documentation request not found."},
        )

    if _role_name(user) == RoleName.ADMIN:
        # Admin correction path: approved or completed requests only.
        status = (req.status or "").strip().lower()
        if status not in ("approved", "completed"):
            raise EventDocUploadAuthError(
                403,
                {
                    "code": "request_not_open",
                    "message": "Event media can only be attached to approved or completed documentation requests.",
                },
            )
        return None

    status = (req.status or "").strip().lower()
    if status == "completed":
        raise EventDocUploadAuthError(
            403,
            {
                "code": "request_completed",
                "message": (
                    "This documentation request is complete. "
                    "Ask an administrator to add late or replacement files."
                ),
            },
        )
    if status != "approved":
        raise EventDocUploadAuthError(
            403,
            {
                "code": "request_not_open",
                "message": "Documentation request is not open for member uploads.",
            },
        )

    assignment = assignment_crud.get_for_request_member(
        db, request_id=request_id, member_id=user.id
    )
    if assignment is None or assignment.member_id != user.id:
        raise EventDocUploadAuthError(
            403,
            {
                "code": "assignment_required",
                "message": "You are not assigned to upload documentation for this event.",
            },
        )

    a_status = (assignment.status or "").strip().lower()
    if a_status == PENDING_ACCEPTANCE or a_status == "assigned":
        raise EventDocUploadAuthError(
            403,
            {
                "code": "assignment_not_accepted",
                "message": "Accept this assignment before uploading documentation.",
            },
        )
    if a_status == DECLINED:
        raise EventDocUploadAuthError(
            403,
            {
                "code": "assignment_declined",
                "message": "Declined assignments cannot upload documentation.",
            },
        )
    if a_status not in MEMBER_UPLOAD_ASSIGNMENT_STATUSES:
        raise EventDocUploadAuthError(
            403,
            {
                "code": "assignment_not_active",
                "message": "This assignment is not active for uploads.",
            },
        )

    role = _normalize_task_role(assignment.task_role)
    if role == ROLE_PHOTOGRAPHER:
        if is_video:
            raise EventDocUploadAuthError(
                422,
                {
                    "code": "role_file_type_mismatch",
                    "message": "Photographers may upload photos only.",
                },
            )
    elif role == ROLE_VIDEOGRAPHER:
        if not is_video:
            raise EventDocUploadAuthError(
                422,
                {
                    "code": "role_file_type_mismatch",
                    "message": "Videographers may upload videos only.",
                },
            )
    else:
        raise EventDocUploadAuthError(
            403,
            {
                "code": "unsupported_assignment_role",
                "message": "Only photographer or videographer assignments can upload event documentation.",
            },
        )

    return assignment
