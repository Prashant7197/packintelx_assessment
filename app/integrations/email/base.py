"""Contract for sending a report from a customer's own connected mailbox.

The sender is never chosen from request input: the delivery service resolves the
``EmailConnection`` owned by the authenticated customer, obtains a valid access token for it and
passes both here. Implementations report ``success=True`` only when the provider confirmed the
submission and returned a message id.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class Attachment:
    filename: str
    content: bytes
    mime_type: str


@dataclass(frozen=True, slots=True)
class OutboundEmail:
    sender: str
    recipient: str
    subject: str
    text_body: str
    html_body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class EmailSendResult:
    success: bool
    provider_message_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    auth_error: bool = False  # access token rejected: caller may refresh once and retry
    outcome_unknown: bool = False  # e.g. timeout after sending: never treat as SENT


@runtime_checkable
class EmailSender(Protocol):
    provider: str

    async def send(self, message: OutboundEmail, access_token: str) -> EmailSendResult:
        """Send ``message`` with the customer's (already validated) OAuth access token."""
        ...
