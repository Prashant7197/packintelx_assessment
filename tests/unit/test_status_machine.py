from __future__ import annotations

import pytest

from app.core.exceptions import InvalidStateTransitionError
from app.models.analysis_request import AnalysisRequest
from app.models.enums import AnalysisStatus as S
from app.services.status import can_transition, transition


def _analysis(status: S = S.QUEUED) -> AnalysisRequest:
    return AnalysisRequest(status=status)


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        (S.QUEUED, S.RUNNING, True),
        (S.QUEUED, S.FAILED, True),
        (S.RUNNING, S.COMPLETED, True),
        (S.RUNNING, S.FAILED, True),
        (S.QUEUED, S.COMPLETED, False),
        (S.COMPLETED, S.RUNNING, False),
        (S.COMPLETED, S.FAILED, False),
        (S.FAILED, S.RUNNING, False),
        (S.RUNNING, S.QUEUED, False),
    ],
)
def test_transition_matrix(current, target, allowed):
    assert can_transition(current, target) is allowed


def test_running_sets_started_at():
    a = _analysis()
    transition(a, S.RUNNING)
    assert a.status == S.RUNNING and a.started_at is not None and a.completed_at is None


def test_completed_sets_completed_at_and_clears_error():
    a = _analysis(S.RUNNING)
    a.error_code = "stale"
    transition(a, S.COMPLETED)
    assert a.completed_at is not None
    assert a.error_code is None and a.error_message is None


def test_failed_records_error_with_defaults():
    a = _analysis()
    transition(a, S.FAILED)
    assert a.status == S.FAILED
    assert a.error_code == "analysis_failed"
    assert a.error_message
    assert a.started_at is not None and a.completed_at is not None


def test_failed_truncates_long_message():
    a = _analysis(S.RUNNING)
    transition(a, S.FAILED, error_code="llm_unavailable", error_message="x" * 5000)
    assert a.error_code == "llm_unavailable"
    assert len(a.error_message) == 1000


def test_invalid_transition_raises():
    a = _analysis(S.COMPLETED)
    with pytest.raises(InvalidStateTransitionError):
        transition(a, S.RUNNING)
    assert a.status == S.COMPLETED
