"""n8n webhook client: signed POST to the reusable competitive-analysis workflow.

Retry policy (exponential backoff, ``N8N_MAX_ATTEMPTS``):

* Retried: connection errors / connect timeouts (request never reached n8n), HTTP 429, 502, 503,
  504. Re-sending is safe because nothing was started, or n8n explicitly refused.
* Not retried: read timeouts. n8n may already be running the job, and a resend could start a
  duplicate run. The run is treated as started (unconfirmed); if no callback arrives the
  watchdog marks it FAILED with ``workflow_timeout``.
* Not retried: other 4xx (e.g. 401 signature rejected, 404 workflow not active) are
  configuration errors and fail the analysis immediately.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx

from app.core.config import Settings
from app.integrations.workflow.base import DispatchRequest, DispatchResult
from app.integrations.workflow.signing import canonical_json, sign

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 502, 503, 504}

ClientFactory = Callable[[], httpx.AsyncClient]


class N8nDispatcher:
    name = "n8n"

    def __init__(self, settings: Settings, client_factory: ClientFactory | None = None) -> None:
        if not settings.n8n_webhook_url or settings.packintel_workflow_secret is None:
            raise ValueError("n8n dispatcher requires N8N_WEBHOOK_URL and PACKINTEL_WORKFLOW_SECRET")
        self._url = settings.n8n_webhook_url
        self._secret = settings.packintel_workflow_secret.get_secret_value()
        self._max_attempts = settings.n8n_max_attempts
        self._backoff = settings.n8n_retry_backoff_seconds
        timeout = httpx.Timeout(
            settings.n8n_read_timeout_seconds, connect=settings.n8n_connect_timeout_seconds
        )
        self._client_factory = client_factory or (lambda: httpx.AsyncClient(timeout=timeout))

    async def dispatch(self, request: DispatchRequest) -> DispatchResult:
        body = canonical_json(request.payload)
        last_error = "unknown error"

        async with self._client_factory() as client:
            for attempt in range(1, self._max_attempts + 1):
                # Re-sign per attempt so the timestamp stays inside n8n's replay window.
                headers = {"Content-Type": "application/json", **sign(self._secret, "trigger", body)}
                try:
                    response = await client.post(self._url, content=body, headers=headers)
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    last_error = f"connection failed ({type(exc).__name__})"
                except httpx.ReadTimeout:
                    logger.warning(
                        "n8n read timeout for analysis %s; treating as started (unconfirmed)",
                        request.analysis_id,
                    )
                    return DispatchResult(accepted=True, confirmed=False)
                except httpx.HTTPError as exc:
                    last_error = f"HTTP error ({type(exc).__name__})"
                else:
                    if response.status_code in (200, 201, 202):
                        return DispatchResult(
                            accepted=True, external_execution_id=_execution_id(response)
                        )
                    if response.status_code not in RETRYABLE_STATUS:
                        logger.error(
                            "n8n rejected analysis %s with HTTP %s",
                            request.analysis_id,
                            response.status_code,
                        )
                        return DispatchResult(
                            accepted=False,
                            error_code="workflow_rejected",
                            error_message=(
                                f"The analysis workflow rejected the request "
                                f"(HTTP {response.status_code})."
                            ),
                        )
                    last_error = f"HTTP {response.status_code}"

                logger.warning(
                    "n8n dispatch attempt %s/%s for analysis %s failed: %s",
                    attempt,
                    self._max_attempts,
                    request.analysis_id,
                    last_error,
                )
                if attempt < self._max_attempts:
                    await asyncio.sleep(self._backoff * 2 ** (attempt - 1))

        return DispatchResult(
            accepted=False,
            error_code="workflow_unavailable",
            error_message=(
                f"The analysis workflow could not be reached after {self._max_attempts} "
                f"attempts ({last_error})."
            ),
        )


def _execution_id(response: httpx.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    value = data.get("execution_id") if isinstance(data, dict) else None
    return str(value)[:128] if value else None
