from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.workflow_execution import WorkflowExecution
from app.repositories.base import BaseRepository


class WorkflowExecutionRepository(BaseRepository[WorkflowExecution]):
    model = WorkflowExecution

    async def latest_for_analysis(
        self, analysis_id: uuid.UUID, customer_id: uuid.UUID
    ) -> WorkflowExecution | None:
        stmt = (
            select(WorkflowExecution)
            .where(
                WorkflowExecution.analysis_id == analysis_id,
                WorkflowExecution.customer_id == customer_id,
            )
            .order_by(WorkflowExecution.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
