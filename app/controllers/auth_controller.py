from __future__ import annotations

from app.models.customer import Customer
from app.schemas.auth import CustomerResponse, LoginRequest, RegisterRequest, TokenResponse
from app.services.auth_service import AuthService


class AuthController:
    """Maps HTTP-level auth use cases to the service and shapes responses."""

    def __init__(self, service: AuthService) -> None:
        self.service = service

    async def register(self, data: RegisterRequest) -> CustomerResponse:
        customer = await self.service.register(data)
        return CustomerResponse.model_validate(customer)

    async def login(self, data: LoginRequest) -> TokenResponse:
        _, token = await self.service.authenticate(data)
        return TokenResponse(
            access_token=token.token, expires_in=token.expires_in, expires_at=token.expires_at
        )

    @staticmethod
    def me(customer: Customer) -> CustomerResponse:
        return CustomerResponse.model_validate(customer)
