"""Competitive-analysis use cases. Every operation is scoped to the authenticated customer."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, DomainValidationError, NotFoundError
from app.models.analysis_report import AnalysisReport
from app.models.analysis_request import AnalysisRequest
from app.models.customer import Customer
from app.models.email_delivery import EmailDelivery
from app.models.enums import AnalysisStatus
from app.repositories import (
    AnalysisRepository,
    EmailConnectionRepository,
    EmailDeliveryRepository,
    ReportRepository,
)
from app.schemas.analysis import AnalysisCreateRequest
from app.utils.text import normalize_email

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AnalysisWithDelivery:
    analysis: AnalysisRequest
    latest_delivery: EmailDelivery | None
    report_available: bool


class AnalysisService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.analyses = AnalysisRepository(session)
        self.reports = ReportRepository(session)
        self.deliveries = EmailDeliveryRepository(session)
        self.connections = EmailConnectionRepository(session)

    # ------------------------------------------------------------------ commands

    async def create(self, customer: Customer, data: AnalysisCreateRequest) -> AnalysisWithDelivery:
        await self._ensure_recipient_differs_from_sender(customer, data.recipient_email)

        competitor_1, competitor_2 = data.competitors
        analysis = AnalysisRequest(
            customer_id=customer.id,  # owner comes from the JWT, never from the payload
            company_name=data.company.name,
            company_website=str(data.company.website) if data.company.website else None,
            company_description=data.company.description,
            competitor_1_name=competitor_1.name,
            competitor_1_website=str(competitor_1.website),
            competitor_2_name=competitor_2.name,
            competitor_2_website=str(competitor_2.website),
            priorities=[p.value for p in data.priorities],
            recipient_email=data.recipient_email,
            status=AnalysisStatus.QUEUED,
        )
        await self.analyses.add(analysis)
        # Committed before the workflow is dispatched (background task), so the record always
        # exists when n8n calls back.
        await self.session.commit()
        logger.info("Analysis %s created for customer %s", analysis.id, customer.id)
        return AnalysisWithDelivery(analysis=analysis, latest_delivery=None, report_available=False)

    async def _ensure_recipient_differs_from_sender(
        self, customer: Customer, recipient_email: str
    ) -> None:
        connection = await self.connections.get_active_for_customer(customer.id)
        if (
            connection is not None
            and connection.sender_email
            and normalize_email(connection.sender_email) == normalize_email(recipient_email)
        ):
            raise DomainValidationError(
                "The report recipient must be different from your connected sender account.",
                code="recipient_equals_sender",
            )

    # ------------------------------------------------------------------- queries

    async def get(self, customer: Customer, analysis_id: uuid.UUID) -> AnalysisWithDelivery:
        analysis = await self._get_owned(customer, analysis_id)
        delivery = await self.deliveries.latest_for_analysis(analysis.id, customer.id)
        report = None
        if analysis.status == AnalysisStatus.COMPLETED:
            report = await self.reports.get_for_analysis(analysis.id, customer.id)
        return AnalysisWithDelivery(analysis, delivery, report_available=report is not None)

    async def list(
        self,
        customer: Customer,
        *,
        status: AnalysisStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[Sequence[AnalysisWithDelivery], int]:
        items, total = await self.analyses.list_for_customer(
            customer.id, status=status, limit=limit, offset=offset
        )
        deliveries = await self.deliveries.latest_for_analyses((a.id for a in items), customer.id)
        return (
            [
                AnalysisWithDelivery(
                    a, deliveries.get(a.id), report_available=a.status == AnalysisStatus.COMPLETED
                )
                for a in items
            ],
            total,
        )

    async def get_report(
        self, customer: Customer, analysis_id: uuid.UUID
    ) -> tuple[AnalysisRequest, AnalysisReport]:
        analysis = await self._get_owned(customer, analysis_id)
        if analysis.status == AnalysisStatus.FAILED:
            raise ConflictError(
                "The analysis failed, so no report is available.",
                code="analysis_failed",
                details={
                    "status": analysis.status,
                    "error_code": analysis.error_code,
                    "error_message": analysis.error_message,
                },
            )
        if analysis.status != AnalysisStatus.COMPLETED:
            raise ConflictError(
                "The report is not ready yet.",
                code="report_not_ready",
                details={"status": analysis.status},
            )
        report = await self.reports.get_for_analysis(analysis.id, customer.id)
        if report is None:
            raise NotFoundError("Report not found.", code="report_not_found")
        return analysis, report

    async def _get_owned(self, customer: Customer, analysis_id: uuid.UUID) -> AnalysisRequest:
        analysis = await self.analyses.get_for_customer(analysis_id, customer.id)
        if analysis is None:
            # Same 404 whether it doesn't exist or belongs to someone else (no enumeration).
            raise NotFoundError("Analysis not found.", code="analysis_not_found")
        return analysis
