from __future__ import annotations

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import burn_verification_time, hash_password, needs_rehash, verify_password
from app.auth.tokens import IssuedToken, create_access_token
from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.models.customer import Customer
from app.repositories.customer import CustomerRepository
from app.schemas.auth import LoginRequest, RegisterRequest

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.customers = CustomerRepository(session)

    async def register(self, data: RegisterRequest) -> Customer:
        if await self.customers.get_by_email(data.email) is not None:
            raise ConflictError("An account with this email already exists.", code="email_taken")
        customer = Customer(
            email=data.email,
            hashed_password=hash_password(data.password),
            full_name=data.full_name,
            company_name=data.company_name,
        )
        try:
            await self.customers.add(customer)
            await self.session.commit()
        except IntegrityError as exc:  # concurrent registration race
            await self.session.rollback()
            raise ConflictError(
                "An account with this email already exists.", code="email_taken"
            ) from exc
        logger.info("Customer registered: %s", customer.id)
        return customer

    async def authenticate(self, data: LoginRequest) -> tuple[Customer, IssuedToken]:
        customer = await self.customers.get_by_email(data.email)
        if customer is None:
            burn_verification_time(data.password)
            raise AuthenticationError("Incorrect email or password.", code="invalid_credentials")
        if not verify_password(data.password, customer.hashed_password):
            raise AuthenticationError("Incorrect email or password.", code="invalid_credentials")
        if not customer.is_active:
            raise AuthenticationError("Account is disabled.", code="account_disabled")

        if needs_rehash(customer.hashed_password):
            customer.hashed_password = hash_password(data.password)
            await self.session.commit()

        return customer, create_access_token(customer.id, self.settings)
