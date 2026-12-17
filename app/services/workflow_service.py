"""Workflow orchestration: dispatch to n8n, callback processing, and the stale-run watchdog.

Lifecycle::

    POST /analyses ─► AnalysisRequest(QUEUED) ─► 202 to client
                          │ (background task)
                          ▼
                  WorkflowExecution(PENDING) ─► signed POST to n8n webhook (retries)
                          │ accepted                      │ rejected / unreachable
                          ▼                               ▼
          execution TRIGGERED, analysis RUNNING     execution FAILED, analysis FAILED
                          │
             n8n ─► signed POST /workflows/n8n/callback
                          ▼
     report validated + grounded + rendered ─► AnalysisReport, analysis COMPLETED
     or failure reported                     ─► analysis FAILED (error code/message)

These are internal operations triggered by the system (background task, signed callback,
watchdog), not by a customer request. Ownership always comes from the stored rows.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.workflow.base import AnalysisDispatcher, DispatchRequest, DispatchResult
from app.models.analysis_report import AnalysisReport
from app.models.analysis_request import AnalysisRequest
from app.models.enums import AnalysisStatus, WorkflowExecutionStatus
from app.models.workflow_execution import WorkflowExecution
from app.schemas.report import CompetitiveReport
from app.schemas.workflow import WorkflowCallback, WorkflowErrorNotice
from app.services import status as status_machine
from app.services.report_quality import enforce_grounding
from app.services.report_renderer import render_report
from app.utils.time import utcnow

logger = logging.getLogger(__name__)

TERMINAL_EXECUTION = frozenset({WorkflowExecutionStatus.SUCCEEDED, WorkflowExecutionStatus.FAILED})
ACTIVE_EXECUTION = frozenset(
    {WorkflowExecutionStatus.PENDING, WorkflowExecutionStatus.TRIGGERED, WorkflowExecutionStatus.RUNNING}
)


class CallbackNotFoundError(Exception):
    """No execution matches the (execution_id, analysis_id) pair."""


@dataclass(frozen=True, slots=True)
class CallbackOutcome:
    result: Literal["accepted", "duplicate_ignored", "report_rejected", "ignored"]
    analysis_status: AnalysisStatus
    detail: str | None = None


def build_workflow_payload(analysis: AnalysisRequest, execution: WorkflowExecution) -> dict:
    """Input sent to n8n. Deliberately excludes customer identity, recipient email and secrets."""
    return {
        "analysis_id": str(analysis.id),
        "execution_id": str(execution.id),
        "attempt": execution.attempt,
        "company": {
            "name": analysis.company_name,
            "website": analysis.company_website,
            "description": analysis.company_description,
        },
        "competitors": [
            {"name": analysis.competitor_1_name, "website": analysis.competitor_1_website},
            {"name": analysis.competitor_2_name, "website": analysis.competitor_2_website},
        ],
        "priorities": list(analysis.priorities or []),
    }


class WorkflowService:
    def __init__(
        self, session: AsyncSession, settings: Settings, dispatcher: AnalysisDispatcher | None = None
    ) -> None:
        self.session = session
        self.settings = settings
        self.dispatcher = dispatcher

    # ------------------------------------------------------------------ dispatch

    async def dispatch(self, analysis_id: uuid.UUID) -> None:
        assert self.dispatcher is not None
        analysis = await self.session.get(AnalysisRequest, analysis_id)
        if analysis is None or analysis.status != AnalysisStatus.QUEUED:
            return

        previous = await self.session.scalar(
            select(func.count()).select_from(WorkflowExecution)
            .where(WorkflowExecution.analysis_id == analysis.id)
        )
        execution = WorkflowExecution(
            analysis_id=analysis.id,
            customer_id=analysis.customer_id,
            workflow_name=self.settings.workflow_name,
            attempt=(previous or 0) + 1,
            status=WorkflowExecutionStatus.PENDING,
        )
        self.session.add(execution)
        await self.session.commit()

        request = DispatchRequest(
            analysis_id=analysis.id,
            execution_id=execution.id,
            payload=build_workflow_payload(analysis, execution),
        )
        try:
            result = await self.dispatcher.dispatch(request)
        except Exception:  # a dispatcher bug must never lose the analysis
            logger.exception("Dispatcher %s raised for analysis %s", self.dispatcher.name, analysis.id)
            result = DispatchResult(
                accepted=False,
                error_code="workflow_dispatch_error",
                error_message="The analysis workflow could not be started.",
            )

        if not result.accepted and not result.error_code:
            # Deferred backend: nothing was dispatched; keep the analysis QUEUED.
            await self.session.delete(execution)
            await self.session.commit()
            return
        await self._record_dispatch(execution.id, analysis.id, result)

    async def _record_dispatch(
        self, execution_id: uuid.UUID, analysis_id: uuid.UUID, result: DispatchResult
    ) -> None:
        # Lock both rows: a fast workflow may already have called back (race with this update).
        execution = await self._lock_execution(execution_id)
        analysis = await self._lock_analysis(analysis_id)
        now = utcnow()

        if execution.status in TERMINAL_EXECUTION:
            await self.session.commit()  # callback won the race; nothing to do
            return

        if result.accepted:
            execution.status = WorkflowExecutionStatus.TRIGGERED
            execution.triggered_at = now
            execution.external_execution_id = result.external_execution_id
            if analysis.status == AnalysisStatus.QUEUED:
                status_machine.transition(analysis, AnalysisStatus.RUNNING)
            logger.info(
                "Analysis %s dispatched (execution %s, n8n %s, confirmed=%s)",
                analysis.id, execution.id, result.external_execution_id, result.confirmed,
            )
        else:
            execution.status = WorkflowExecutionStatus.FAILED
            execution.finished_at = now
            execution.error_code = result.error_code
            execution.error_message = result.error_message
            if analysis.status not in status_machine.TERMINAL_STATUSES:
                status_machine.transition(
                    analysis,
                    AnalysisStatus.FAILED,
                    error_code=result.error_code,
                    error_message=result.error_message,
                )
            logger.warning("Analysis %s dispatch failed: %s", analysis.id, result.error_code)
        await self.session.commit()

    # ------------------------------------------------------------------ callback

    async def handle_callback(self, callback: WorkflowCallback) -> CallbackOutcome:
        execution = await self.session.scalar(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.id == callback.execution_id,
                WorkflowExecution.analysis_id == callback.analysis_id,
            )
            .with_for_update()
        )
        if execution is None:
            raise CallbackNotFoundError
        analysis = await self._lock_analysis(execution.analysis_id)
        now = utcnow()

        if execution.status in TERMINAL_EXECUTION or analysis.status in status_machine.TERMINAL_STATUSES:
            execution.duplicate_callbacks += 1
            await self.session.commit()
            logger.info("Duplicate/late callback ignored for execution %s", execution.id)
            return CallbackOutcome("duplicate_ignored", analysis.status)

        execution.callback_received_at = now
        if callback.n8n_execution_id and not execution.external_execution_id:
            execution.external_execution_id = callback.n8n_execution_id
        if analysis.status == AnalysisStatus.QUEUED:
            status_machine.transition(analysis, AnalysisStatus.RUNNING)

        if callback.status == "failed":
            error = callback.error
            code = error.code if error else "workflow_failed"
            message = error.message if error else "The analysis workflow failed."
            self._fail(execution, analysis, code, message)
            await self.session.commit()
            logger.warning("Analysis %s failed in workflow: %s", analysis.id, code)
            return CallbackOutcome("accepted", analysis.status)

        # --- completed: validate, ground, render, persist
        problem = None
        report: CompetitiveReport | None = None
        if callback.report is None:
            problem = "The workflow returned no report."
        elif not callback.evidence:
            problem = "The workflow returned a report without any research evidence."
        else:
            try:
                report = CompetitiveReport.model_validate(callback.report)
            except ValidationError as exc:
                problem = f"The generated report did not match the report schema ({exc.error_count()} errors)."
                logger.warning("Report validation failed for %s: %s", analysis.id, exc.errors()[:5])

        if report is None:
            self._fail(execution, analysis, "report_validation_failed", problem or "Invalid report.")
            await self.session.commit()
            return CallbackOutcome("report_rejected", analysis.status, problem)

        quality = enforce_grounding(report, callback.evidence, analysis)
        llm = callback.llm
        llm_label = f"{llm.provider}/{llm.model}" if llm and llm.model else (llm.provider if llm else "LLM")
        rendered = render_report(report, callback.evidence, generated_at=now, llm_label=llm_label)

        self.session.add(
            AnalysisReport(
                analysis_id=analysis.id,
                customer_id=analysis.customer_id,  # owner from the stored analysis, not the callback
                structured_data=report.model_dump(mode="json"),
                markdown_content=rendered.markdown,
                html_content=rendered.html,
                sources=[e.model_dump(mode="json") for e in callback.evidence],
                llm_provider=llm.provider if llm else None,
                llm_model=llm.model if llm else None,
                schema_version=report.schema_version,
                report_metadata={
                    "quality": quality.as_dict(),
                    "research_summary": callback.research_summary or {},
                    "evidence_count": len(callback.evidence),
                    "workflow_execution_id": str(execution.id),
                    "n8n_execution_id": execution.external_execution_id,
                },
            )
        )
        execution.status = WorkflowExecutionStatus.SUCCEEDED
        execution.finished_at = now
        status_machine.transition(analysis, AnalysisStatus.COMPLETED)
        try:
            await self.session.commit()
        except IntegrityError:  # concurrent duplicate callback inserted the report first
            await self.session.rollback()
            return CallbackOutcome("duplicate_ignored", AnalysisStatus.COMPLETED)
        logger.info(
            "Analysis %s completed: %s sources, %s facts dropped, %s prices dropped",
            analysis.id, len(callback.evidence), quality.dropped_facts, quality.dropped_price_plans,
        )
        return CallbackOutcome("accepted", analysis.status)

    async def handle_error_notice(self, notice: WorkflowErrorNotice) -> CallbackOutcome:
        """The n8n error workflow reports a crash (e.g. a node threw before sending a result)."""
        execution = await self.session.scalar(
            select(WorkflowExecution)
            .where(
                WorkflowExecution.external_execution_id == notice.n8n_execution_id,
                WorkflowExecution.workflow_name == self.settings.workflow_name,
            )
            .order_by(WorkflowExecution.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if execution is None:
            return CallbackOutcome("ignored", AnalysisStatus.FAILED, "unknown n8n execution")
        analysis = await self._lock_analysis(execution.analysis_id)
        if execution.status in TERMINAL_EXECUTION or analysis.status in status_machine.TERMINAL_STATUSES:
            execution.duplicate_callbacks += 1
            await self.session.commit()
            return CallbackOutcome("duplicate_ignored", analysis.status)

        # Raw n8n error text stays in server logs; the customer sees only the failed step.
        logger.error(
            "Workflow crashed for analysis %s at node %r: %s",
            analysis.id, notice.failed_node, (notice.message or "")[:500],
        )
        step = f" at step '{notice.failed_node}'" if notice.failed_node else ""
        execution.callback_received_at = utcnow()
        self._fail(execution, analysis, "workflow_error", f"The analysis workflow failed{step}.")
        await self.session.commit()
        return CallbackOutcome("accepted", analysis.status)

    # ------------------------------------------------------------------ watchdog

    async def fail_stale_runs(self) -> int:
        """Fail analyses whose workflow never reported back within ``workflow_timeout_seconds``."""
        cutoff = utcnow() - timedelta(seconds=self.settings.workflow_timeout_seconds)
        stale_executions = (
            await self.session.scalars(
                select(WorkflowExecution)
                .where(
                    WorkflowExecution.status.in_(ACTIVE_EXECUTION),
                    func.coalesce(WorkflowExecution.triggered_at, WorkflowExecution.created_at) < cutoff,
                )
                .with_for_update(skip_locked=True)
            )
        ).all()
        stale_queued = (
            await self.session.scalars(
                select(AnalysisRequest)
                .where(AnalysisRequest.status == AnalysisStatus.QUEUED, AnalysisRequest.created_at < cutoff)
                .with_for_update(skip_locked=True)
            )
        ).all()

        count = 0
        for execution in stale_executions:
            analysis = await self.session.get(AnalysisRequest, execution.analysis_id)
            self._fail(
                execution, analysis, "workflow_timeout",
                "The analysis workflow did not report a result in time.",
            )
            count += 1
        for analysis in stale_queued:
            if analysis.status == AnalysisStatus.QUEUED:
                status_machine.transition(
                    analysis, AnalysisStatus.FAILED, error_code="dispatch_timeout",
                    error_message="The analysis could not be started in time.",
                )
                count += 1
        await self.session.commit()
        if count:
            logger.warning("Watchdog failed %s stale analyses", count)
        return count

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _fail(
        execution: WorkflowExecution, analysis: AnalysisRequest | None, code: str, message: str
    ) -> None:
        execution.status = WorkflowExecutionStatus.FAILED
        execution.finished_at = utcnow()
        execution.error_code = code
        execution.error_message = message[:1000]
        if analysis is not None and analysis.status not in status_machine.TERMINAL_STATUSES:
            status_machine.transition(
                analysis, AnalysisStatus.FAILED, error_code=code, error_message=message
            )

    async def _lock_execution(self, execution_id: uuid.UUID) -> WorkflowExecution:
        execution = await self.session.scalar(
            select(WorkflowExecution)
            .where(WorkflowExecution.id == execution_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert execution is not None
        return execution

    async def _lock_analysis(self, analysis_id: uuid.UUID) -> AnalysisRequest:
        analysis = await self.session.scalar(
            select(AnalysisRequest)
            .where(AnalysisRequest.id == analysis_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert analysis is not None
        return analysis
