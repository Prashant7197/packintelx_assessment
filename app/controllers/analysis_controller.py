from __future__ import annotations

import uuid

from app.core.config import Settings
from app.models.analysis_request import AnalysisRequest
from app.models.customer import Customer
from app.models.email_delivery import EmailDelivery
from app.models.enums import AnalysisPriority, AnalysisStatus
from app.schemas.analysis import (
    AnalysisCreateRequest,
    AnalysisLinks,
    AnalysisResponse,
    AnalysisSummary,
    CompanyView,
    CompetitorView,
    EmailDeliveryState,
    EmailDeliveryView,
    ErrorInfo,
    ReportResponse,
)
from app.schemas.common import Page
from app.services.analysis_service import AnalysisService, AnalysisWithDelivery


class AnalysisController:
    """HTTP-facing orchestration: calls the service and maps domain objects to API schemas."""

    def __init__(self, service: AnalysisService, settings: Settings) -> None:
        self.service = service
        self.settings = settings

    async def create(self, customer: Customer, data: AnalysisCreateRequest) -> AnalysisResponse:
        return self._to_response(await self.service.create(customer, data))

    async def get(self, customer: Customer, analysis_id: uuid.UUID) -> AnalysisResponse:
        return self._to_response(await self.service.get(customer, analysis_id))

    async def list(
        self,
        customer: Customer,
        *,
        status: AnalysisStatus | None,
        limit: int,
        offset: int,
    ) -> Page[AnalysisSummary]:
        items, total = await self.service.list(customer, status=status, limit=limit, offset=offset)
        return Page[AnalysisSummary](
            items=[self._to_summary(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_report(self, customer: Customer, analysis_id: uuid.UUID) -> ReportResponse:
        analysis, report = await self.service.get_report(customer, analysis_id)
        return ReportResponse(
            report_id=report.id,
            analysis_id=analysis.id,
            status=analysis.status,
            structured_data=report.structured_data,
            markdown_content=report.markdown_content,
            sources=report.sources,
            llm_provider=report.llm_provider,
            llm_model=report.llm_model,
            schema_version=report.schema_version,
            report_metadata=report.report_metadata or {},
            generated_at=report.created_at,
        )

    async def get_report_markdown(self, customer: Customer, analysis_id: uuid.UUID) -> str:
        _, report = await self.service.get_report(customer, analysis_id)
        return report.markdown_content

    async def get_report_html(self, customer: Customer, analysis_id: uuid.UUID) -> str:
        _, report = await self.service.get_report(customer, analysis_id)
        return report.html_content or ""

    # ------------------------------------------------------------------ mapping

    def _links(self, analysis_id: uuid.UUID) -> AnalysisLinks:
        base = f"{self.settings.api_v1_prefix}/analyses/{analysis_id}"
        return AnalysisLinks(self=base, report=f"{base}/report")

    @staticmethod
    def _delivery_view(delivery: EmailDelivery | None) -> EmailDeliveryView:
        if delivery is None:
            return EmailDeliveryView(status=EmailDeliveryState.NOT_REQUESTED)
        error = (
            ErrorInfo(code=delivery.error_code, message=delivery.error_message)
            if delivery.error_code or delivery.error_message
            else None
        )
        return EmailDeliveryView(
            status=EmailDeliveryState(delivery.status),
            sender_email=delivery.sender_email,
            recipient_email=delivery.recipient_email,
            sent_at=delivery.sent_at,
            error=error,
        )

    def _to_response(self, item: AnalysisWithDelivery) -> AnalysisResponse:
        a: AnalysisRequest = item.analysis
        error = (
            ErrorInfo(code=a.error_code, message=a.error_message)
            if a.status == AnalysisStatus.FAILED
            else None
        )
        return AnalysisResponse(
            id=a.id,
            status=a.status,
            company=CompanyView(
                name=a.company_name, website=a.company_website, description=a.company_description
            ),
            competitors=[
                CompetitorView(name=a.competitor_1_name, website=a.competitor_1_website),
                CompetitorView(name=a.competitor_2_name, website=a.competitor_2_website),
            ],
            priorities=[AnalysisPriority(p) for p in a.priorities],
            recipient_email=a.recipient_email,
            error=error,
            report_available=item.report_available,
            email_delivery=self._delivery_view(item.latest_delivery),
            created_at=a.created_at,
            updated_at=a.updated_at,
            started_at=a.started_at,
            completed_at=a.completed_at,
            links=self._links(a.id),
        )

    @staticmethod
    def _to_summary(item: AnalysisWithDelivery) -> AnalysisSummary:
        a = item.analysis
        return AnalysisSummary(
            id=a.id,
            status=a.status,
            company_name=a.company_name,
            competitor_names=[a.competitor_1_name, a.competitor_2_name],
            recipient_email=a.recipient_email,
            email_delivery_status=(
                EmailDeliveryState(item.latest_delivery.status)
                if item.latest_delivery
                else EmailDeliveryState.NOT_REQUESTED
            ),
            created_at=a.created_at,
            completed_at=a.completed_at,
        )
