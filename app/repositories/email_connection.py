from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select

from app.models.email_connection import EmailConnection
from app.models.enums import EmailConnectionStatus, EmailProvider
from app.repositories.base import BaseRepository


class EmailConnectionRepository(BaseRepository[EmailConnection]):
    model = EmailConnection

    async def list_for_customer(self, customer_id: uuid.UUID) -> Sequence[EmailConnection]:
        stmt = (
            select(EmailConnection)
            .where(EmailConnection.customer_id == customer_id)
            .order_by(EmailConnection.created_at)
        )
        return (await self.session.execute(stmt)).scalars().all()

    async def get_active_for_customer(
        self, customer_id: uuid.UUID, provider: EmailProvider = EmailProvider.GMAIL
    ) -> EmailConnection | None:
        """The sender account for this customer. Selection is keyed ONLY on the owner id."""
        stmt = select(EmailConnection).where(
            EmailConnection.customer_id == customer_id,
            EmailConnection.provider == provider,
            EmailConnection.status == EmailConnectionStatus.ACTIVE,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_for_customer(
        self, customer_id: uuid.UUID, provider: EmailProvider = EmailProvider.GMAIL, *, lock: bool = False
    ) -> EmailConnection | None:
        stmt = select(EmailConnection).where(
            EmailConnection.customer_id == customer_id, EmailConnection.provider == provider
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_by_sender(
        self, sender_email: str, provider: EmailProvider = EmailProvider.GMAIL
    ) -> EmailConnection | None:
        stmt = select(EmailConnection).where(
            EmailConnection.provider == provider,
            EmailConnection.sender_email == sender_email,
            EmailConnection.status == EmailConnectionStatus.ACTIVE,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
