"""Background jobs that run outside the request/response cycle with their own DB session."""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.core.config import Settings
from app.db.session import get_sessionmaker
from app.integrations.workflow.base import AnalysisDispatcher
from app.services.email_delivery_service import EmailDeliveryService
from app.services.workflow_service import WorkflowService

logger = logging.getLogger(__name__)


async def dispatch_analysis_job(
    analysis_id: uuid.UUID, dispatcher: AnalysisDispatcher, settings: Settings
) -> None:
    """Started via FastAPI BackgroundTasks right after the 202 response is sent."""
    try:
        async with get_sessionmaker()() as session:
            await WorkflowService(session, settings, dispatcher).dispatch(analysis_id)
    except Exception:  # never crash the worker; the watchdog fails the analysis if needed
        logger.exception("Dispatch job crashed for analysis %s", analysis_id)


async def watchdog_loop(settings: Settings) -> None:
    """Periodically fail stale workflow runs and stuck email deliveries (lifespan task)."""
    while True:
        await asyncio.sleep(settings.watchdog_interval_seconds)
        try:
            async with get_sessionmaker()() as session:
                await WorkflowService(session, settings).fail_stale_runs()
            async with get_sessionmaker()() as session:
                await EmailDeliveryService(session, settings, None, None).fail_stuck_deliveries()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Watchdog iteration failed")
