from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, status
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from app.api.deps import AnalysisControllerDep, DispatcherDep, EmailControllerDep, SettingsDep
from app.auth.dependencies import CurrentCustomer
from app.core.config import get_settings
from app.services.jobs import dispatch_analysis_job
from app.models.enums import AnalysisStatus
from app.schemas.analysis import AnalysisCreateRequest, AnalysisResponse, AnalysisSummary, ReportResponse
from app.schemas.common import ERROR_RESPONSES, ErrorResponse, Page
from app.schemas.email import EmailDeliveryRecord, SendEmailRequest

router = APIRouter(prefix="/analyses", tags=["analyses"])

_settings = get_settings()


@router.post(
    "",
    response_model=AnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit a competitive analysis request",
    description=(
        "Creates an analysis owned by the authenticated customer and returns it in `QUEUED` "
        "state. The reusable n8n workflow is then triggered in the background (status moves to "
        "`RUNNING`, then `COMPLETED` or `FAILED`). Poll `GET /analyses/{id}` for progress. "
        "Ownership is derived from the JWT; unknown body fields (e.g. `customer_id`) are rejected."
    ),
    responses=ERROR_RESPONSES,
)
async def create_analysis(
    data: AnalysisCreateRequest,
    customer: CurrentCustomer,
    controller: AnalysisControllerDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    background_tasks: BackgroundTasks,
) -> AnalysisResponse:
    response = await controller.create(customer, data)
    background_tasks.add_task(dispatch_analysis_job, response.id, dispatcher, settings)
    return response


@router.get(
    "",
    response_model=Page[AnalysisSummary],
    summary="List the caller's analyses (newest first)",
    responses={401: ERROR_RESPONSES[401], 422: ERROR_RESPONSES[422]},
)
async def list_analyses(
    customer: CurrentCustomer,
    controller: AnalysisControllerDep,
    status_filter: Annotated[AnalysisStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=_settings.max_page_size)] = _settings.default_page_size,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AnalysisSummary]:
    return await controller.list(customer, status=status_filter, limit=limit, offset=offset)


@router.get(
    "/{analysis_id}",
    response_model=AnalysisResponse,
    summary="Get analysis status, error info and email-delivery status",
    responses=ERROR_RESPONSES,
)
async def get_analysis(
    analysis_id: uuid.UUID,
    customer: CurrentCustomer,
    controller: AnalysisControllerDep,
) -> AnalysisResponse:
    return await controller.get(customer, analysis_id)


@router.get(
    "/{analysis_id}/report",
    response_model=ReportResponse,
    summary="Get the generated report: structured JSON (default), ?format=markdown or ?format=html",
    responses={
        **ERROR_RESPONSES,
        409: {"model": ErrorResponse, "description": "Report not ready, or analysis failed"},
        200: {"content": {"text/markdown": {}, "text/html": {}}},
    },
)
async def get_report(
    analysis_id: uuid.UUID,
    customer: CurrentCustomer,
    controller: AnalysisControllerDep,
    format: Annotated[Literal["json", "markdown", "html"], Query()] = "json",
) -> ReportResponse | Response:
    if format == "markdown":
        body = await controller.get_report_markdown(customer, analysis_id)
        return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")
    if format == "html":
        body = await controller.get_report_html(customer, analysis_id)
        return HTMLResponse(
            body,
            # The report embeds third-party text: forbid scripts/objects even though it is escaped.
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
        )
    return await controller.get_report(customer, analysis_id)


@router.post(
    "/{analysis_id}/send-email",
    response_model=EmailDeliveryRecord,
    status_code=status.HTTP_201_CREATED,
    summary="Email the report FROM your connected Gmail TO a recipient",
    description=(
        "Sends the completed report using the authenticated customer's own Gmail connection. "
        "The sender cannot be chosen: any sender-related field is rejected (422). "
        "`recipient_email` defaults to the analysis' recipient and must differ from the sender. "
        "201 = Gmail confirmed the submission (status `SENT`, `provider_message_id` set). "
        "502 `email_delivery_failed` = the attempt was recorded as `FAILED` (details.delivery); the "
        "analysis itself stays `COMPLETED`."
    ),
    responses={
        **ERROR_RESPONSES,
        409: {"model": ErrorResponse, "description": "Report not ready, Gmail not connected/invalid, delivery in progress"},
        502: {"model": ErrorResponse, "description": "Gmail did not accept the message (delivery FAILED)"},
    },
)
async def send_email(
    analysis_id: uuid.UUID,
    customer: CurrentCustomer,
    controller: EmailControllerDep,
    data: SendEmailRequest | None = None,
) -> EmailDeliveryRecord:
    return await controller.send(customer, analysis_id, data.recipient_email if data else None)


@router.get(
    "/{analysis_id}/email-deliveries",
    response_model=list[EmailDeliveryRecord],
    summary="Delivery history for one of your analyses (newest first)",
    responses=ERROR_RESPONSES,
)
async def delivery_history(
    analysis_id: uuid.UUID, customer: CurrentCustomer, controller: EmailControllerDep
) -> list[EmailDeliveryRecord]:
    return await controller.history(customer, analysis_id)
