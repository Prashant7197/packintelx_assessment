from __future__ import annotations

import logging

from app.integrations.workflow.base import DispatchRequest, DispatchResult

logger = logging.getLogger(__name__)


class DeferredDispatcher:
    """Queue-only strategy: no workflow engine configured, so the analysis stays QUEUED."""

    name = "deferred"

    async def dispatch(self, request: DispatchRequest) -> DispatchResult:
        logger.info("Analysis %s queued; no workflow backend configured", request.analysis_id)
        return DispatchResult(accepted=False)
