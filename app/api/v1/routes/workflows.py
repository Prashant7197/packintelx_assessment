from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request

from app.api.deps import WorkflowControllerDep
from app.integrations.workflow.signing import SIGNATURE_HEADER, TIMESTAMP_HEADER
from app.schemas.common import ErrorResponse
from app.schemas.workflow import CallbackAck, WorkflowCallback, WorkflowErrorNotice

router = APIRouter(prefix="/workflows", tags=["workflows (machine-to-machine)"])


@router.post(
    "/n8n/callback",
    response_model=CallbackAck,
    summary="n8n result callback (HMAC-signed, not for customers)",
    description=(
        "Called by the n8n workflow when an analysis finishes or fails. Authenticated with "
        f"`{TIMESTAMP_HEADER}` + `{SIGNATURE_HEADER}` (HMAC-SHA256 over the raw body using the "
        "shared workflow secret, 5-minute replay window). Idempotent: callbacks for an execution "
        "that is already finished return `duplicate_ignored`."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": WorkflowCallback.model_json_schema()}},
        }
    },
    responses={
        401: {"model": ErrorResponse, "description": "Bad or missing signature"},
        404: {"model": ErrorResponse, "description": "Unknown execution/analysis pair"},
        422: {"model": ErrorResponse, "description": "Malformed payload"},
    },
)
async def n8n_callback(
    request: Request,
    controller: WorkflowControllerDep,
    x_packintel_timestamp: Annotated[str | None, Header()] = None,
    x_packintel_signature: Annotated[str | None, Header()] = None,
) -> CallbackAck:
    body = await request.body()  # raw bytes: the signature covers the exact body
    return await controller.handle_callback(body, x_packintel_timestamp, x_packintel_signature)


@router.post(
    "/n8n/error",
    response_model=CallbackAck,
    summary="n8n error-workflow notification (HMAC-signed, not for customers)",
    description=(
        "Called by the n8n error workflow when the main workflow crashes before it can send a "
        "result. Matched on the n8n execution id; the analysis is marked FAILED immediately "
        "instead of waiting for the watchdog timeout."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": WorkflowErrorNotice.model_json_schema()}},
        }
    },
    responses={401: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def n8n_error(
    request: Request,
    controller: WorkflowControllerDep,
    x_packintel_timestamp: Annotated[str | None, Header()] = None,
    x_packintel_signature: Annotated[str | None, Header()] = None,
) -> CallbackAck:
    body = await request.body()
    return await controller.handle_error_notice(body, x_packintel_timestamp, x_packintel_signature)
