from __future__ import annotations

import html
import uuid

from app.core.config import Settings
from app.core.exceptions import UpstreamError
from app.integrations.google.oauth import SCOPES
from app.models.customer import Customer
from app.models.email_connection import EmailConnection
from app.models.email_delivery import EmailDelivery
from app.models.enums import EmailDeliveryStatus
from app.schemas.analysis import EmailDeliveryState, ErrorInfo
from app.schemas.email import (
    AuthorizationResponse,
    DisconnectResponse,
    EmailConnectionView,
    EmailDeliveryRecord,
)
from app.services.email_connection_service import ConnectResult, EmailConnectionService
from app.services.email_delivery_service import EmailDeliveryService


def connection_view(c: EmailConnection) -> EmailConnectionView:
    return EmailConnectionView.model_validate(c)


def delivery_record(d: EmailDelivery) -> EmailDeliveryRecord:
    error = ErrorInfo(code=d.error_code, message=d.error_message) if d.error_code else None
    return EmailDeliveryRecord(
        id=d.id, analysis_id=d.analysis_id, provider=d.provider, status=EmailDeliveryState(d.status),
        sender_email=d.sender_email, recipient_email=d.recipient_email, subject=d.subject,
        provider_message_id=d.provider_message_id, error=error, created_at=d.created_at,
        sending_started_at=d.sending_started_at, sent_at=d.sent_at, failed_at=d.failed_at,
    )


class EmailController:
    def __init__(
        self,
        settings: Settings,
        connections: EmailConnectionService,
        deliveries: EmailDeliveryService | None = None,
    ) -> None:
        self.settings = settings
        self.connections = connections
        self.deliveries = deliveries

    async def authorize(self, customer: Customer, login_hint: str | None) -> AuthorizationResponse:
        start = await self.connections.start_authorization(customer, login_hint)
        return AuthorizationResponse(
            authorization_url=start.url,
            state_expires_at=start.expires_at,
            redirect_uri=self.settings.google_oauth_redirect_uri,
            scopes=list(SCOPES),
        )

    async def callback(self, state: str | None, code: str | None, error: str | None) -> tuple[int, str]:
        result = await self.connections.complete_authorization(state=state, code=code, error=error)
        return (200 if result.success else 400), _callback_page(result)

    async def list(self, customer: Customer) -> list[EmailConnectionView]:
        return [connection_view(c) for c in await self.connections.list(customer)]

    async def disconnect(self, customer: Customer) -> DisconnectResponse:
        connection, revoked = await self.connections.disconnect(customer)
        return DisconnectResponse(
            provider=connection.provider, sender_email=connection.sender_email,
            status=connection.status, provider_revoked=revoked,
        )

    async def send(self, customer: Customer, analysis_id: uuid.UUID, recipient: str | None) -> EmailDeliveryRecord:
        assert self.deliveries is not None
        delivery = await self.deliveries.send_report(customer, analysis_id, recipient)
        record = delivery_record(delivery)
        if delivery.status != EmailDeliveryStatus.SENT:
            # Analysis stays COMPLETED; only the delivery failed. Never reported as sent.
            raise UpstreamError(
                record.error.message if record.error else "The email could not be sent.",
                code="email_delivery_failed",
                details={"delivery": record.model_dump(mode="json")},
            )
        return record

    async def history(self, customer: Customer, analysis_id: uuid.UUID) -> list[EmailDeliveryRecord]:
        assert self.deliveries is not None
        return [delivery_record(d) for d in await self.deliveries.list_for_analysis(customer, analysis_id)]


def _callback_page(result: ConnectResult) -> str:
    """Minimal browser page shown after Google redirects back. Contains no tokens."""
    if result.success:
        title, body = "Gmail connected", (
            f"<p>The Gmail account <strong>{html.escape(result.sender_email or '')}</strong> is now connected "
            "and will be used as the sender for your reports.</p><p>You can close this window.</p>"
        )
    else:
        title, body = "Gmail connection failed", (
            f"<p>{html.escape(result.message)}</p><p>Error code: <code>{html.escape(result.error_code or '')}</code></p>"
        )
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{title}</title><style>body{{font-family:system-ui,sans-serif;max-width:560px;"
        "margin:64px auto;padding:0 16px;color:#1f2937}</style></head>"
        f"<body><h1>{title}</h1>{body}"
        f"<p data-status=\"{'connected' if result.success else 'failed'}\" "
        f"data-error-code=\"{html.escape(result.error_code or '')}\"></p></body></html>"
    )
