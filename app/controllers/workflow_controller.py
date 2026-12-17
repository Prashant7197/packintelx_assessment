from __future__ import annotations

import logging

from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, DomainValidationError, NotFoundError
from app.integrations.workflow.signing import Purpose, SignatureError, verify_signature
from app.schemas.workflow import CallbackAck, WorkflowCallback, WorkflowErrorNotice
from app.services.workflow_service import CallbackNotFoundError, WorkflowService

logger = logging.getLogger(__name__)


class WorkflowController:
    """Verifies and processes n8n result callbacks. Signature check happens before parsing."""

    def __init__(self, service: WorkflowService, settings: Settings) -> None:
        self.service = service
        self.settings = settings

    def _verify(self, purpose: Purpose, body: bytes, timestamp: str | None, signature: str | None) -> None:
        secret = self.settings.packintel_workflow_secret
        if secret is None:
            raise NotFoundError()  # callbacks disabled when no workflow backend is configured
        if len(body) > self.settings.callback_max_body_bytes:
            raise DomainValidationError("Callback body too large.", code="payload_too_large")
        try:
            verify_signature(
                secret.get_secret_value(),
                purpose,
                body,
                timestamp,
                signature,
                tolerance_seconds=self.settings.callback_signature_tolerance_seconds,
            )
        except SignatureError as exc:
            logger.warning("Rejected workflow %s: %s", purpose, exc)
            raise AuthenticationError(
                "Invalid callback signature.", code="invalid_signature"
            ) from exc

    async def handle_error_notice(
        self, body: bytes, timestamp: str | None, signature: str | None
    ) -> CallbackAck:
        self._verify("error", body, timestamp, signature)
        try:
            notice = WorkflowErrorNotice.model_validate_json(body)
        except ValidationError as exc:
            raise DomainValidationError("Malformed error notice.", code="invalid_callback") from exc
        outcome = await self.service.handle_error_notice(notice)
        return CallbackAck(
            result=outcome.result, analysis_status=outcome.analysis_status, detail=outcome.detail
        )

    async def handle_callback(
        self, body: bytes, timestamp: str | None, signature: str | None
    ) -> CallbackAck:
        self._verify("callback", body, timestamp, signature)

        try:
            callback = WorkflowCallback.model_validate_json(body)
        except ValidationError as exc:
            raise DomainValidationError(
                "Malformed callback payload.",
                code="invalid_callback",
                details=[{"loc": list(map(str, e["loc"])), "msg": e["msg"]} for e in exc.errors()[:20]],
            ) from exc

        try:
            outcome = await self.service.handle_callback(callback)
        except CallbackNotFoundError as exc:
            raise NotFoundError("Unknown workflow execution.", code="execution_not_found") from exc
        return CallbackAck(
            result=outcome.result, analysis_status=outcome.analysis_status, detail=outcome.detail
        )
