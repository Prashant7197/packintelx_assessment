"""Gmail API sender: ``POST /gmail/v1/users/me/messages/send`` with the customer's own token.

``users/me`` always means "the account that owns this access token", so the message can only be
sent from the connected mailbox. The ``From`` header is set to that verified address too.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import httpx

from app.core.config import Settings
from app.integrations.email.base import EmailSendResult, OutboundEmail

logger = logging.getLogger(__name__)
ClientFactory = Callable[[], httpx.AsyncClient]


def build_mime(message: OutboundEmail) -> bytes:
    mime = EmailMessage()
    mime["From"] = message.sender
    mime["To"] = message.recipient
    mime["Subject"] = message.subject
    mime["Date"] = formatdate(localtime=False, usegmt=True)
    mime["Message-ID"] = make_msgid(domain="packintel.local")
    for name, value in message.headers.items():
        mime[name] = value
    mime.set_content(message.text_body)
    if message.html_body:
        mime.add_alternative(message.html_body, subtype="html")
    for att in message.attachments:
        maintype, _, subtype = att.mime_type.partition("/")
        mime.add_attachment(att.content, maintype=maintype, subtype=subtype, filename=att.filename)
    return mime.as_bytes()


class GmailSender:
    provider = "GMAIL"

    def __init__(self, settings: Settings, client_factory: ClientFactory | None = None) -> None:
        self._url = f"{settings.gmail_api_base_url.rstrip('/')}/gmail/v1/users/me/messages/send"
        timeout = settings.google_http_timeout_seconds
        self._client_factory = client_factory or (lambda: httpx.AsyncClient(timeout=timeout))

    async def send(self, message: OutboundEmail, access_token: str) -> EmailSendResult:
        raw = base64.urlsafe_b64encode(build_mime(message)).decode()
        try:
            async with self._client_factory() as client:
                response = await client.post(
                    self._url,
                    json={"raw": raw},
                    headers={"Authorization": f"Bearer {access_token}"},
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return EmailSendResult(
                False, error_code="gmail_unavailable",
                error_message=f"Gmail API unreachable ({type(exc).__name__}); the email was not sent.",
            )
        except httpx.TimeoutException:
            # The request reached Google but no answer: it may or may not have been sent.
            return EmailSendResult(
                False, error_code="gmail_timeout", outcome_unknown=True,
                error_message="Gmail API did not respond in time; delivery could not be confirmed.",
            )
        except httpx.HTTPError as exc:
            return EmailSendResult(False, error_code="gmail_unavailable",
                                   error_message=f"Gmail API request failed ({type(exc).__name__}).")

        body: dict = {}
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = {}
        if response.status_code == 200 and isinstance(body, dict) and body.get("id"):
            return EmailSendResult(True, provider_message_id=str(body["id"]))

        reason = _reason(body)
        status = response.status_code
        if status == 200:
            return EmailSendResult(False, error_code="gmail_unconfirmed", outcome_unknown=True,
                                   error_message="Gmail returned no message id; delivery not confirmed.")
        if status == 401:
            return EmailSendResult(False, error_code="gmail_auth_failed", auth_error=True,
                                   error_message="Gmail rejected the access token.")
        if status == 403:
            code = "gmail_insufficient_scope" if "scope" in reason.lower() or "permission" in reason.lower() else "gmail_forbidden"
            return EmailSendResult(False, error_code=code, error_message=f"Gmail refused to send: {reason}"[:500])
        if status == 400:
            return EmailSendResult(False, error_code="gmail_rejected", error_message=f"Gmail rejected the message: {reason}"[:500])
        if status == 429:
            return EmailSendResult(False, error_code="gmail_rate_limited", error_message="Gmail sending limit reached; try later.")
        return EmailSendResult(False, error_code="gmail_unavailable",
                               error_message=f"Gmail API error (HTTP {status}); the email was not sent.")


def _reason(body: dict) -> str:
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err.get("status") or "")
    return str(err or "")
