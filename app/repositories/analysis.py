from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select

from app.models.analysis_request import AnalysisRequest
from app.models.enums import AnalysisStatus
from app.repositories.base import BaseRepository


class AnalysisRepository(BaseRepository[AnalysisRequest]):
    """All reads are scoped by ``customer_id``; there is no public unscoped lookup."""

    model = AnalysisRequest

    async def get_for_customer(
        self, analysis_id: uuid.UUID, customer_id: uuid.UUID
    ) -> AnalysisRequest | None:
        stmt = select(AnalysisRequest).where(
            AnalysisRequest.id == analysis_id,
            AnalysisRequest.customer_id == customer_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_customer(
        self,
        customer_id: uuid.UUID,
        *,
        status: AnalysisStatus | None = None,
        limit: int,
        offset: int,
    ) -> tuple[Sequence[AnalysisRequest], int]:
        filters = [AnalysisRequest.customer_id == customer_id]
        if status is not None:
            filters.append(AnalysisRequest.status == status)

        total = (
            await self.session.execute(select(func.count()).select_from(AnalysisRequest).where(*filters))
        ).scalar_one()
        stmt = (
            select(AnalysisRequest)
            .where(*filters)
            .order_by(AnalysisRequest.created_at.desc(), AnalysisRequest.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = (await self.session.execute(stmt)).scalars().all()
        return items, total
