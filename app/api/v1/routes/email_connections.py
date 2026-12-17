from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from app.api.deps import EmailControllerDep
from app.auth.dependencies import CurrentCustomer
from app.schemas.common import ErrorResponse
from app.schemas.email import (
    AuthorizationResponse,
    DisconnectResponse,
    EmailConnectionView,
    GmailAuthorizeRequest,
)

router = APIRouter(prefix="/email-connections", tags=["email connections (Gmail OAuth)"])


@router.post(
    "/gmail/authorize",
    response_model=AuthorizationResponse,
    summary="Start connecting YOUR Gmail account (returns the Google consent URL)",
    description=(
        "Creates a single-use, 10-minute OAuth state bound to the authenticated customer (with "
        "PKCE) and returns Google's consent URL. Open it in a browser and approve; Google then "
        "redirects to the callback, which stores the encrypted tokens for this customer. The "
        "connected (Google-verified) address becomes the only sender used for your reports."
    ),
    responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
async def authorize(
    customer: CurrentCustomer,
    controller: EmailControllerDep,
    data: GmailAuthorizeRequest | None = None,
) -> AuthorizationResponse:
    return await controller.authorize(customer, data.login_hint if data else None)


@router.get(
    "/gmail/callback",
    response_class=HTMLResponse,
    summary="OAuth redirect target (opened by the browser, authenticated by the state value)",
    responses={400: {"description": "Invalid/expired/used state, consent denied or provider error"}},
)
async def callback(
    controller: EmailControllerDep,
    state: Annotated[str | None, Query(max_length=200)] = None,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> HTMLResponse:
    status_code, page = await controller.callback(state, code, error)
    return HTMLResponse(
        page,
        status_code=status_code,
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
    )


@router.get(
    "",
    response_model=list[EmailConnectionView],
    summary="List your email connections (metadata only, never tokens)",
    responses={401: {"model": ErrorResponse}},
)
async def list_connections(customer: CurrentCustomer, controller: EmailControllerDep) -> list[EmailConnectionView]:
    return await controller.list(customer)


@router.delete(
    "/gmail",
    response_model=DisconnectResponse,
    summary="Disconnect your Gmail account (revokes the grant at Google, deletes stored tokens)",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def disconnect(customer: CurrentCustomer, controller: EmailControllerDep) -> DisconnectResponse:
    return await controller.disconnect(customer)
