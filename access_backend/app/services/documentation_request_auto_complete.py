"""Legacy documentation auto-complete helper.

Request completion is Admin-confirmed. This helper remains import-compatible
but no longer transitions a request or calendar event to completed.
"""

from __future__ import annotations

from sqlalchemy.orm import Session


def maybe_auto_complete_documentation_request(
    db: Session,
    request_id: int | None,
) -> bool:
    """No-op. Automatic request completion is disabled.

    Always returns False. Does not change request status, calendar status, or
    send completion notifications. Admin confirmation is required.
    """
    return False
