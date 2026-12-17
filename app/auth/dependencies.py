"""Authentication dependencies.

The *only* way a request is associated with a customer is the verified JWT ``sub`` claim,
re-checked against the database on every request (deleted/deactivated customers lose access
immediately). Customer IDs in request bodies or query strings are never used for ownership.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import decode_access_token
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.db.session import get_db_session
from app.models.customer import Customer
from app.repositories.customer import CustomerRepository

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT access token obtained from POST /api/v1/auth/login",
)


async def get_current_customer(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Customer:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing bearer token.")
    claims = decode_access_token(credentials.credentials, settings)
    customer = await CustomerRepository(session).get_by_id(claims.customer_id)
    if customer is None or not customer.is_active:
        raise AuthenticationError()
    return customer


CurrentCustomer = Annotated[Customer, Depends(get_current_customer)]
