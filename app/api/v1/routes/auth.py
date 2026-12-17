from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import AuthControllerDep
from app.auth.dependencies import CurrentCustomer
from app.schemas.auth import CustomerResponse, LoginRequest, RegisterRequest, TokenResponse
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a customer account",
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def register(data: RegisterRequest, controller: AuthControllerDep) -> CustomerResponse:
    return await controller.register(data)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Exchange email + password for a JWT access token",
    responses={401: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def login(data: LoginRequest, controller: AuthControllerDep) -> TokenResponse:
    return await controller.login(data)


@router.get(
    "/me",
    response_model=CustomerResponse,
    summary="The authenticated customer",
    responses={401: {"model": ErrorResponse}},
)
async def me(customer: CurrentCustomer, controller: AuthControllerDep) -> CustomerResponse:
    return controller.me(customer)
