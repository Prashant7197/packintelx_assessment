from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.customer import Customer
from app.repositories.base import BaseRepository
from app.utils.text import normalize_email


class CustomerRepository(BaseRepository[Customer]):
    model = Customer

    async def get_by_id(self, customer_id: uuid.UUID) -> Customer | None:
        return await self._get_unscoped(customer_id)

    async def get_by_email(self, email: str) -> Customer | None:
        stmt = select(Customer).where(Customer.email == normalize_email(email))
        return (await self.session.execute(stmt)).scalar_one_or_none()
