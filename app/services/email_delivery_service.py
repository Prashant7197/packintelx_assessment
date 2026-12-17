"""Send a customer's report FROM that customer's connected Gmail TO a chosen recipient.

Delivery lifecycle (independent of the analysis status)::

    PENDING ──► SENDING ──► SENT     (only with a provider-confirmed message id)
       │           │
       └───────────┴──────► FAILED   (error_code + message; never SENT)

Sender selection: ``EmailConnection`` WHERE customer_id = <JWT customer>. There is no request
parameter that can influence it.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ConflictError, DomainValidationError, NotFoundError
from app.integrations.email.base import EmailSender, EmailSendResult
from app.models.analysis_request import AnalysisRequest
from app.models.customer import Customer
from app.models.email_connection import EmailConnection
from app.models.email_delivery import EmailDelivery
from app.models.enums import AnalysisStatus, EmailConnectionStatus, EmailDeliveryStatus
from app.repositories import (
    AnalysisRepository,
    EmailConnectionRepository,
    EmailDeliveryRepository,
    ReportRepository,
)
from app.services.email_composer import compose_report_email, subject_for
from app.services.email_connection_service import ConnectionUnusableError, EmailConnectionService
from app.utils.text import normalize_email
from app.utils.time import utcnow

logger = logging.getLogger(__name__)
IN_FLIGHT = (EmailDeliveryStatus.PENDING, EmailDeliveryStatus.SENDING)


class EmailDeliveryService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        connections: EmailConnectionService,
        sender: EmailSender | None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.connection_service = connections
        self.sender = sender
        self.analyses = AnalysisRepository(session)
        self.reports = ReportRepository(session)
        self.deliveries = EmailDeliveryRepository(session)
        self.connections = EmailConnectionRepository(session)

    async def list_for_analysis(self, customer: Customer, analysis_id: uuid.UUID) -> list[EmailDelivery]:
        await self._owned_analysis(customer, analysis_id)
        return list(await self.deliveries.list_for_analysis(analysis_id, customer.id))

    async def send_report(
        self, customer: Customer, analysis_id: uuid.UUID, recipient_email: str | None
    ) -> EmailDelivery:
        # 1. Ownership + report availability (another customer's analysis -> 404).
        analysis = await self._owned_analysis(customer, analysis_id)
        if analysis.status != AnalysisStatus.COMPLETED:
            code = "analysis_failed" if analysis.status == AnalysisStatus.FAILED else "report_not_ready"
            raise ConflictError("The report is not available for sending.", code=code,
                                details={"status": analysis.status})
        report = await self.reports.get_for_analysis(analysis.id, customer.id)
        if report is None:
            raise NotFoundError("Report not found.", code="report_not_found")

        # 2. Sender = the caller's own connection, nothing else.
        connection = await self.connections.get_for_customer(customer.id)
        if connection is None or connection.status == EmailConnectionStatus.REVOKED:
            raise ConflictError("Connect your Gmail account before sending reports.", code="email_not_connected")
        if connection.status != EmailConnectionStatus.ACTIVE or not connection.sender_email:
            raise ConflictError(
                "Your Gmail connection needs to be re-authorized before sending.",
                code="email_connection_invalid",
                details={"connection_status": connection.status, "last_error_code": connection.last_error_code},
            )

        # 3. Recipient: explicit, or the one chosen with the analysis. Never the sender itself.
        recipient = normalize_email(recipient_email or analysis.recipient_email)
        if recipient == normalize_email(connection.sender_email):
            raise DomainValidationError(
                "The recipient must be different from your connected sender account.",
                code="recipient_equals_sender",
            )

        # 4. One in-flight delivery per analysis (double-submit protection).
        latest = await self.deliveries.latest_for_analysis(analysis.id, customer.id)
        if latest is not None and latest.status in IN_FLIGHT:
            raise ConflictError("A delivery for this report is already in progress.", code="delivery_in_progress")

        if self.sender is None:
            raise ConflictError("Email sending is not configured.", code="gmail_not_configured")

        delivery = EmailDelivery(
            analysis_id=analysis.id,
            customer_id=customer.id,  # from the JWT
            email_connection_id=connection.id,
            provider=connection.provider.value,
            sender_email=connection.sender_email,  # from the verified connection
            recipient_email=recipient,
            subject=subject_for(analysis),
            status=EmailDeliveryStatus.PENDING,
        )
        self.session.add(delivery)
        await self.session.commit()

        # 5. Obtain a valid token (refresh if needed).
        try:
            token = await self.connection_service.access_token_for(connection)
        except ConnectionUnusableError as exc:
            return await self._fail(delivery, exc.code, exc.message)

        delivery.status = EmailDeliveryStatus.SENDING
        delivery.sending_started_at = utcnow()
        await self.session.commit()

        message = compose_report_email(
            analysis=analysis, report=report, sender_email=connection.sender_email,
            recipient_email=recipient, delivery_id=delivery.id,
        )
        result = await self.sender.send(message, token)
        if result.auth_error:  # token rejected (e.g. revoked at Google): refresh once, retry once
            try:
                token = await self.connection_service.access_token_for(connection, force_refresh=True)
                result = await self.sender.send(message, token)
            except ConnectionUnusableError as exc:
                return await self._fail(delivery, exc.code, exc.message)
            if result.auth_error:
                EmailConnectionService._mark_broken(connection, result.error_code or "gmail_auth_failed",
                                                    result.error_message or "Gmail rejected the credentials.")

        return await self._record(delivery, connection, result)

    async def _record(self, delivery: EmailDelivery, connection: EmailConnection, result: EmailSendResult) -> EmailDelivery:
        if result.success and result.provider_message_id:
            delivery.status = EmailDeliveryStatus.SENT
            delivery.provider_message_id = result.provider_message_id
            delivery.sent_at = utcnow()
            connection.last_used_at = delivery.sent_at
            await self.session.commit()
            await self.session.refresh(delivery)
            logger.info("Delivery %s SENT (provider id %s)", delivery.id, result.provider_message_id)
            return delivery
        return await self._fail(delivery, result.error_code or "email_delivery_failed",
                                result.error_message or "The email could not be sent.")

    async def _fail(self, delivery: EmailDelivery, code: str, message: str) -> EmailDelivery:
        delivery.status = EmailDeliveryStatus.FAILED
        delivery.error_code = code
        delivery.error_message = message[:1000]
        delivery.failed_at = utcnow()
        await self.session.commit()
        await self.session.refresh(delivery)
        logger.warning("Delivery %s FAILED: %s", delivery.id, code)
        return delivery

    async def _owned_analysis(self, customer: Customer, analysis_id: uuid.UUID) -> AnalysisRequest:
        analysis = await self.analyses.get_for_customer(analysis_id, customer.id)
        if analysis is None:
            raise NotFoundError("Analysis not found.", code="analysis_not_found")
        return analysis

    # ---------------------------------------------------------------- watchdog

    async def fail_stuck_deliveries(self) -> int:
        """Deliveries left PENDING/SENDING (e.g. process crash) are failed, never assumed sent."""
        cutoff = utcnow() - timedelta(seconds=self.settings.email_sending_timeout_seconds)
        stuck = (
            await self.session.scalars(
                select(EmailDelivery)
                .where(EmailDelivery.status.in_(IN_FLIGHT), EmailDelivery.created_at < cutoff)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for d in stuck:
            d.status = EmailDeliveryStatus.FAILED
            d.error_code = "delivery_outcome_unknown"
            d.error_message = "Delivery did not complete; it could not be confirmed as sent."
            d.failed_at = utcnow()
        await self.session.commit()
        return len(stuck)
