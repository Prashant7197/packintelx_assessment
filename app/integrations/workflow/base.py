"""Contract between the backend and whatever executes the research/LLM workflow.

The workflow service depends only on this protocol; implementations are chosen by
``WORKFLOW_BACKEND`` (``deferred`` or ``n8n``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class DispatchRequest:
    """Everything the workflow needs. Contains no customer identity and no secrets."""

    analysis_id: uuid.UUID
    execution_id: uuid.UUID
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """Outcome of handing an analysis to the workflow engine.

    ``accepted`` – the engine acknowledged the job (analysis moves to RUNNING).
    ``confirmed`` – False when the request may have been received but no response arrived
                    (e.g. read timeout); the run is treated as started and the watchdog
                    fails it if no callback ever arrives.
    ``external_execution_id`` – engine-side id, if returned synchronously.
    ``error_code`` / ``error_message`` – safe, client-presentable failure info.
    """

    accepted: bool
    confirmed: bool = True
    external_execution_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None


@runtime_checkable
class AnalysisDispatcher(Protocol):
    name: str

    async def dispatch(self, request: DispatchRequest) -> DispatchResult:
        """Submit the analysis for execution. Must not raise for expected provider failures."""
        ...
