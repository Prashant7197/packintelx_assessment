"""Analysis status state machine.

    QUEUED ──► RUNNING ──► COMPLETED
       │          │
       └──────────┴─────► FAILED

COMPLETED and FAILED are terminal. Email delivery has its own independent status, so an
analysis can be COMPLETED while its email delivery FAILED.
"""

from __future__ import annotations

from app.core.exceptions import InvalidStateTransitionError
from app.models.analysis_request import AnalysisRequest
from app.models.enums import AnalysisStatus
from app.utils.time import utcnow

ALLOWED_TRANSITIONS: dict[AnalysisStatus, frozenset[AnalysisStatus]] = {
    AnalysisStatus.QUEUED: frozenset({AnalysisStatus.RUNNING, AnalysisStatus.FAILED}),
    AnalysisStatus.RUNNING: frozenset({AnalysisStatus.COMPLETED, AnalysisStatus.FAILED}),
    AnalysisStatus.COMPLETED: frozenset(),
    AnalysisStatus.FAILED: frozenset(),
}

TERMINAL_STATUSES = frozenset({AnalysisStatus.COMPLETED, AnalysisStatus.FAILED})


def can_transition(current: AnalysisStatus, target: AnalysisStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def transition(
    analysis: AnalysisRequest,
    target: AnalysisStatus,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    """Apply a validated status change and maintain the timestamp/error fields."""
    current = AnalysisStatus(analysis.status)
    if not can_transition(current, target):
        raise InvalidStateTransitionError(
            f"Cannot move analysis from {current} to {target}.",
            details={"current": current, "target": target},
        )
    now = utcnow()
    analysis.status = target
    if target == AnalysisStatus.RUNNING:
        analysis.started_at = now
    elif target in TERMINAL_STATUSES:
        analysis.completed_at = now
        if analysis.started_at is None:
            analysis.started_at = now
    if target == AnalysisStatus.FAILED:
        analysis.error_code = error_code or "analysis_failed"
        analysis.error_message = (error_message or "The analysis could not be completed.")[:1000]
    else:
        analysis.error_code = None
        analysis.error_message = None
