"""Unit tests for the Google OAuth client, Gmail sender and credential cipher (no network)."""

from __future__ import annotations

import base64
import hashlib
from email import message_from_bytes
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.core.config import get_settings
from app.core.crypto import CredentialCipher, CredentialEncryptionError
from app.integrations.email.base import Attachment, OutboundEmail
from app.integrations.email.gmail import GmailSender, build_mime
from app.integrations.google.oauth import (
    GMAIL_SEND_SCOPE,
    GoogleOAuthClient,
    OAuthError,
    TokenSet,
    hash_state,
    new_pkce_pair,
)
from app.utils.time import utcnow


def _client(handler) -> GoogleOAuthClient:
    return GoogleOAuthClient(get_settings(), client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def _sender(handler) -> GmailSender:
    return GmailSender(get_settings(), client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


MSG = OutboundEmail(sender="a@gmail.com", recipient="m@example.com", subject="Report", text_body="hi",
                    html_body="<p>hi</p>", headers={"X-PackIntel-Analysis-Id": "123"},
                    attachments=(Attachment("r.md", b"# r", "text/markdown"),))


# ------------------------------------------------------------------------ PKCE / state


def test_pkce_challenge_is_s256_of_verifier():
    verifier, challenge = new_pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected


def test_state_is_stored_as_hash_only():
    assert hash_state("abc") == hashlib.sha256(b"abc").hexdigest() != "abc"


def test_authorization_url_contents():
    url = _client(lambda r: httpx.Response(500)).authorization_url("STATE", "CHALLENGE", "x@gmail.com")
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert q["state"] == "STATE" and q["code_challenge"] == "CHALLENGE" and q["login_hint"] == "x@gmail.com"
    assert q["access_type"] == "offline" and "consent" in q["prompt"]
    assert GMAIL_SEND_SCOPE in q["scope"].split()
    assert "gmail.readonly" not in q["scope"] and "mail.google.com" not in q["scope"]  # least privilege
    assert "client_secret" not in q


def test_token_set_repr_hides_tokens():
    t = TokenSet(access_token="ACCESS-SECRET", refresh_token="REFRESH-SECRET", expires_at=utcnow(), scopes=[])
    assert "SECRET" not in repr(t)


# ------------------------------------------------------------------------ token endpoint


async def test_exchange_sends_pkce_verifier_and_client_credentials_in_body():
    seen = {}

    def handler(request):
        seen["body"] = parse_qs(request.content.decode())
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3599,
                                         "scope": f"openid {GMAIL_SEND_SCOPE}"})

    tokens = await _client(handler).exchange_code("CODE", "VERIFIER")
    assert tokens.refresh_token == "rt" and GMAIL_SEND_SCOPE in tokens.scopes
    assert seen["body"]["code_verifier"] == ["VERIFIER"] and seen["body"]["grant_type"] == ["authorization_code"]
    assert "client_secret" not in seen["url"] and "CODE" not in seen["url"]


async def test_refresh_keeps_existing_refresh_token_when_google_omits_it():
    tokens = await _client(lambda r: httpx.Response(200, json={"access_token": "new", "expires_in": 3600})).refresh("RT")
    assert tokens.access_token == "new" and tokens.refresh_token == "RT"


@pytest.mark.parametrize(
    ("status", "body", "code", "revoked"),
    [
        (400, {"error": "invalid_grant"}, "gmail_auth_revoked", True),
        (401, {"error": "invalid_client"}, "gmail_client_misconfigured", False),
        (503, {}, "gmail_provider_unavailable", False),
        (400, {"error": "invalid_request"}, "gmail_token_refresh_failed", False),
    ],
)
async def test_refresh_error_mapping(status, body, code, revoked):
    with pytest.raises(OAuthError) as exc:
        await _client(lambda r: httpx.Response(status, json=body)).refresh("RT")
    assert exc.value.code == code and exc.value.revoked is revoked


async def test_token_endpoint_unreachable():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(OAuthError) as exc:
        await _client(handler).refresh("RT")
    assert exc.value.code == "gmail_provider_unavailable"


async def test_revoke_puts_token_in_body_not_url():
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), request.content.decode()
        return httpx.Response(200)

    assert await _client(handler).revoke("TOKEN-123") is True
    assert "TOKEN-123" not in seen["url"] and "TOKEN-123" in seen["body"]


# ------------------------------------------------------------------------ Gmail sender


def test_mime_has_sender_recipient_headers_and_attachment():
    msg = message_from_bytes(build_mime(MSG))
    assert msg["From"] == "a@gmail.com" and msg["To"] == "m@example.com"
    assert msg["X-PackIntel-Analysis-Id"] == "123"
    assert [p.get_filename() for p in msg.walk() if p.get_filename()] == ["r.md"]
    assert {p.get_content_type() for p in msg.walk()} >= {"text/plain", "text/html"}


async def test_send_success_requires_message_id():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"id": "abc", "labelIds": ["SENT"]})

    result = await _sender(handler).send(MSG, "ACCESS")
    assert result.success and result.provider_message_id == "abc" and seen["auth"] == "Bearer ACCESS"

    no_id = await _sender(lambda r: httpx.Response(200, json={})).send(MSG, "ACCESS")
    assert not no_id.success and no_id.error_code == "gmail_unconfirmed" and no_id.outcome_unknown


@pytest.mark.parametrize(
    ("status", "body", "code", "auth_error"),
    [
        (401, {"error": {"message": "invalid creds"}}, "gmail_auth_failed", True),
        (403, {"error": {"message": "Request had insufficient authentication scopes."}}, "gmail_insufficient_scope", False),
        (400, {"error": {"message": "Invalid To header"}}, "gmail_rejected", False),
        (429, {}, "gmail_rate_limited", False),
        (500, {}, "gmail_unavailable", False),
    ],
)
async def test_send_error_classification(status, body, code, auth_error):
    result = await _sender(lambda r: httpx.Response(status, json=body)).send(MSG, "ACCESS")
    assert not result.success and result.error_code == code and result.auth_error is auth_error


async def test_send_connection_error_vs_timeout():
    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    r1 = await _sender(refused).send(MSG, "A")
    r2 = await _sender(slow).send(MSG, "A")
    assert r1.error_code == "gmail_unavailable" and not r1.outcome_unknown
    assert r2.error_code == "gmail_timeout" and r2.outcome_unknown


# ------------------------------------------------------------------------ key rotation


def test_cipher_key_rotation():
    old, new = CredentialCipher.generate_key(), CredentialCipher.generate_key()
    token = CredentialCipher(old).encrypt("refresh-token")
    rotated_cipher = CredentialCipher(f"{new},{old}")
    assert rotated_cipher.decrypt(token) == "refresh-token"  # old ciphertext still readable
    rotated = rotated_cipher.rotate(token)
    assert CredentialCipher(new).decrypt(rotated) == "refresh-token"  # now under the new key
    with pytest.raises(CredentialEncryptionError):
        CredentialCipher(old).decrypt(rotated)


def test_cipher_detects_tampering():
    cipher = CredentialCipher(CredentialCipher.generate_key())
    token = cipher.encrypt("x")
    with pytest.raises(CredentialEncryptionError):
        cipher.decrypt(token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB"))
