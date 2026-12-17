from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest

from app.core.config import get_settings
from app.integrations.workflow.base import DispatchRequest
from app.integrations.workflow.n8n import N8nDispatcher
from app.integrations.workflow.signing import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    SignatureError,
    canonical_json,
    sign,
    verify_signature,
)

SECRET = "s" * 40


class TestSigning:
    def test_roundtrip(self):
        body = b'{"a":1}'
        h = sign(SECRET, "callback", body)
        verify_signature(SECRET, "callback", body, h[TIMESTAMP_HEADER], h[SIGNATURE_HEADER], tolerance_seconds=300)

    def test_tampered_body_rejected(self):
        h = sign(SECRET, "callback", b'{"a":1}')
        with pytest.raises(SignatureError, match="mismatch"):
            verify_signature(SECRET, "callback", b'{"a":2}', h[TIMESTAMP_HEADER], h[SIGNATURE_HEADER], tolerance_seconds=300)

    def test_purpose_is_bound(self):
        """A trigger signature cannot be replayed as a callback signature."""
        body = b"{}"
        h = sign(SECRET, "trigger", body)
        with pytest.raises(SignatureError):
            verify_signature(SECRET, "callback", body, h[TIMESTAMP_HEADER], h[SIGNATURE_HEADER], tolerance_seconds=300)

    def test_wrong_secret_rejected(self):
        h = sign("x" * 40, "callback", b"{}")
        with pytest.raises(SignatureError):
            verify_signature(SECRET, "callback", b"{}", h[TIMESTAMP_HEADER], h[SIGNATURE_HEADER], tolerance_seconds=300)

    def test_replay_outside_window_rejected(self):
        old = int(time.time()) - 3600
        h = sign(SECRET, "callback", b"{}", now=old)
        with pytest.raises(SignatureError, match="tolerance"):
            verify_signature(SECRET, "callback", b"{}", h[TIMESTAMP_HEADER], h[SIGNATURE_HEADER], tolerance_seconds=300)

    @pytest.mark.parametrize(
        ("ts", "sig"), [(None, "v1=abc"), ("123", None), ("abc", "v1=abc"), (str(int(time.time())), "v2=abc")]
    )
    def test_malformed_headers_rejected(self, ts, sig):
        with pytest.raises(SignatureError):
            verify_signature(SECRET, "callback", b"{}", ts, sig, tolerance_seconds=300)

    def test_canonical_json_matches_javascript_stringify(self):
        # JSON.stringify output for this object (compact, insertion order, raw non-ASCII).
        payload = {"name": "Café Ünïcode", "url": "https://a.io/x?y=1&z=2", "list": [1, None, True], "q": 'say "hi"'}
        expected = '{"name":"Café Ünïcode","url":"https://a.io/x?y=1&z=2","list":[1,null,true],"q":"say \\"hi\\""}'
        assert canonical_json(payload).decode() == expected


# ----------------------------------------------------------------------- n8n dispatcher


def _request() -> DispatchRequest:
    aid, eid = uuid.uuid4(), uuid.uuid4()
    return DispatchRequest(aid, eid, {"analysis_id": str(aid), "execution_id": str(eid), "company": {"name": "X"}})


def _dispatcher(handler) -> tuple[N8nDispatcher, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request, len(seen))

    settings = get_settings()
    d = N8nDispatcher(settings, client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(wrapped)))
    return d, seen


async def test_success_sends_signed_canonical_body():
    d, seen = _dispatcher(lambda req, n: httpx.Response(202, json={"accepted": True, "execution_id": 77}))
    request = _request()
    result = await d.dispatch(request)
    assert result.accepted and result.confirmed and result.external_execution_id == "77"

    (sent,) = seen
    assert sent.url == get_settings().n8n_webhook_url
    assert sent.content == canonical_json(request.payload)
    secret = get_settings().packintel_workflow_secret.get_secret_value()
    verify_signature(secret, "trigger", sent.content, sent.headers[TIMESTAMP_HEADER],
                     sent.headers[SIGNATURE_HEADER], tolerance_seconds=300)
    assert json.loads(sent.content)["analysis_id"] == str(request.analysis_id)


async def test_retries_transient_errors_then_succeeds():
    responses = {1: 503, 2: 502}
    d, seen = _dispatcher(lambda req, n: httpx.Response(responses.get(n, 202), json={}))
    result = await d.dispatch(_request())
    assert result.accepted and len(seen) == 3


async def test_connection_errors_exhaust_retries():
    def handler(req, n):
        raise httpx.ConnectError("refused", request=req)

    d, seen = _dispatcher(handler)
    result = await d.dispatch(_request())
    assert not result.accepted
    assert result.error_code == "workflow_unavailable"
    assert len(seen) == get_settings().n8n_max_attempts


async def test_client_error_is_not_retried():
    d, seen = _dispatcher(lambda req, n: httpx.Response(401, json={"accepted": False}))
    result = await d.dispatch(_request())
    assert result.error_code == "workflow_rejected" and "401" in result.error_message
    assert len(seen) == 1


async def test_read_timeout_is_not_retried_and_treated_as_started():
    def handler(req, n):
        raise httpx.ReadTimeout("slow", request=req)

    d, seen = _dispatcher(handler)
    result = await d.dispatch(_request())
    assert result.accepted and not result.confirmed
    assert len(seen) == 1
