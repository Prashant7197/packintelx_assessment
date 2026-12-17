from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import select

from app.models.email_delivery import EmailDelivery
from app.repositories.base import BaseRepository


class EmailDeliveryRepository(BaseRepository[EmailDelivery]):
    model = EmailDelivery

    async def latest_for_analysis(
        self, analysis_id: uuid.UUID, customer_id: uuid.UUID
    ) -> EmailDelivery | None:
        stmt = (
            select(EmailDelivery)
            .where(
                EmailDelivery.analysis_id == analysis_id,
                EmailDelivery.customer_id == customer_id,
            )
            .order_by(EmailDelivery.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def latest_for_analyses(
        self, analysis_ids: Iterable[uuid.UUID], customer_id: uuid.UUID
    ) -> dict[uuid.UUID, EmailDelivery]:
        """Latest delivery per analysis in one query (avoids N+1 on list endpoints)."""
        ids = list(analysis_ids)
        if not ids:
            return {}
        stmt = (
            select(EmailDelivery)
            .where(EmailDelivery.analysis_id.in_(ids), EmailDelivery.customer_id == customer_id)
            .order_by(EmailDelivery.analysis_id, EmailDelivery.created_at.desc())
        )
        latest: dict[uuid.UUID, EmailDelivery] = {}
        for delivery in (await self.session.execute(stmt)).scalars():
            latest.setdefault(delivery.analysis_id, delivery)
        return latest

    async def list_for_analysis(
        self, analysis_id: uuid.UUID, customer_id: uuid.UUID
    ) -> Sequence[EmailDelivery]:
        stmt = (
            select(EmailDelivery)
            .where(EmailDelivery.analysis_id == analysis_id, EmailDelivery.customer_id == customer_id)
            .order_by(EmailDelivery.created_at.desc())
        )
        return (await self.session.execute(stmt)).scalars().all()
