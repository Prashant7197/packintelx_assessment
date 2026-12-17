from __future__ import annotations

import uuid
from typing import Generic, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    """Thin persistence helper. Repositories never commit; services own the transaction."""

    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, instance: ModelT) -> ModelT:
        self.session.add(instance)
        await self.session.flush()
        await self.session.refresh(instance)
        return instance

    async def _get_unscoped(self, entity_id: uuid.UUID) -> ModelT | None:
        """Primary-key lookup WITHOUT ownership checks. Only for trusted internal callers."""
        return await self.session.get(self.model, entity_id)
