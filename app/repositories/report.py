from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.analysis_report import AnalysisReport
from app.repositories.base import BaseRepository


class ReportRepository(BaseRepository[AnalysisReport]):
    model = AnalysisReport

    async def get_for_analysis(
        self, analysis_id: uuid.UUID, customer_id: uuid.UUID
    ) -> AnalysisReport | None:
        stmt = select(AnalysisReport).where(
            AnalysisReport.analysis_id == analysis_id,
            AnalysisReport.customer_id == customer_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
