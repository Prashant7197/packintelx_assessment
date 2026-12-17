from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import EmailStr, field_validator

from app.models.enums import EmailConnectionStatus, EmailProvider
from app.schemas.analysis import EmailDeliveryState, ErrorInfo
from app.schemas.common import APIModel, StrictInputModel
from app.utils.text import normalize_email


class GmailAuthorizeRequest(StrictInputModel):
    """Optional hint for Google's account chooser. It does NOT decide the sender: the sender is
    whatever Google account the customer actually authorizes (verified via Google userinfo)."""

    login_hint: EmailStr | None = None


class AuthorizationResponse(APIModel):
    authorization_url: str
    state_expires_at: datetime
    redirect_uri: str
    scopes: list[str]


class EmailConnectionView(APIModel):
    """Connection metadata only. Tokens and other credentials are never part of any response."""

    id: uuid.UUID
    provider: EmailProvider
    sender_email: str | None
    status: EmailConnectionStatus
    scopes: list[str] | None
    connected_at: datetime | None
    token_expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    last_error_code: str | None
    last_error: str | None


class DisconnectResponse(APIModel):
    provider: EmailProvider
    sender_email: str | None
    status: EmailConnectionStatus
    provider_revoked: bool


class SendEmailRequest(StrictInputModel):
    """Only the destination can be chosen. Sender fields (``from``, ``sender_email``,
    ``email_connection_id`` …) are rejected: the sender is always the caller's own connection."""

    recipient_email: EmailStr | None = None

    @field_validator("recipient_email")
    @classmethod
    def _normalize(cls, value: str | None) -> str | None:
        return normalize_email(value) if value else value


class EmailDeliveryRecord(APIModel):
    id: uuid.UUID
    analysis_id: uuid.UUID
    provider: str
    status: EmailDeliveryState
    sender_email: str | None
    recipient_email: str
    subject: str | None
    provider_message_id: str | None
    error: ErrorInfo | None
    created_at: datetime
    sending_started_at: datetime | None
    sent_at: datetime | None
    failed_at: datetime | None
