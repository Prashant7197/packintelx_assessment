from __future__ import annotations

from sqlalchemy import select

from app.models.oauth_state import OAuthState
from app.repositories.base import BaseRepository


class OAuthStateRepository(BaseRepository[OAuthState]):
    model = OAuthState

    async def get_by_hash_for_update(self, state_hash: str) -> OAuthState | None:
        stmt = select(OAuthState).where(OAuthState.state_hash == state_hash).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()
