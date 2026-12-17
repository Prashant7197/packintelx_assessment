"""Gmail OAuth + customer-specific delivery: integration tests against the MOCK Google provider.

These exercise the real backend code paths (HTTP clients, encryption, DB, routes) with Google
replaced by tools/mock_google in-process. They are NOT evidence of live Gmail delivery.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.api.deps import get_email_sender, get_google_oauth_client
from app.core.config import get_settings
from app.core.crypto import CredentialCipher
from app.integrations.email.gmail import GmailSender
from app.integrations.google.oauth import GoogleOAuthClient
from app.models import (
    AnalysisRequest,
    EmailConnection,
    EmailDelivery,
    EmailDeliveryStatus,
    OAuthState,
    WorkflowExecution,
    WorkflowExecutionStatus,
)
from app.schemas.workflow import WorkflowCallback
from app.services.email_delivery_service import EmailDeliveryService
from app.services.workflow_service import WorkflowService
from app.utils.time import utcnow
from tests import factories
from tests.conftest import API, analysis_payload
from tests.gmail_support import browser_consent, connect_gmail, follow_callback, google_client
from tools.mock_google import server as mock_google

GMAIL_A = "customer.a.sender@gmail.com"
GMAIL_B = "customer.b.sender@gmail.com"
MANAGER_A = "manager.a@example.com"
MANAGER_B = "manager.b@example.com"


@pytest.fixture(autouse=True)
def google(app):
    """Route the backend's Google traffic to the in-process mock provider."""
    mock_google.reset()
    settings = get_settings()
    app.dependency_overrides[get_google_oauth_client] = lambda: GoogleOAuthClient(settings, client_factory=google_client)
    app.dependency_overrides[get_email_sender] = lambda: GmailSender(settings, client_factory=google_client)
    yield mock_google
    app.dependency_overrides.pop(get_google_oauth_client, None)
    app.dependency_overrides.pop(get_email_sender, None)


async def completed_analysis(db_session, client, customer, **payload) -> str:
    """Submit via the API, then deliver a workflow result through the real callback service."""
    r = await client.post(f"{API}/analyses", json=analysis_payload(**payload), headers=customer["headers"])
    assert r.status_code == 202, r.text
    analysis = await db_session.get(AnalysisRequest, uuid.UUID(r.json()["id"]))
    execution = WorkflowExecution(analysis_id=analysis.id, customer_id=analysis.customer_id,
                                  workflow_name="competitive-analysis", status=WorkflowExecutionStatus.TRIGGERED)
    db_session.add(execution)
    await db_session.commit()
    names = (analysis.company_name, analysis.competitor_1_name, analysis.competitor_2_name)
    callback = factories.callback_payload(analysis.id, execution.id, report_data=factories.report(*names),
                                          evidence_data=factories.evidence(*names))
    outcome = await WorkflowService(db_session, get_settings()).handle_callback(WorkflowCallback.model_validate(callback))
    assert outcome.result == "accepted"
    return str(analysis.id)


PAYLOAD_B = dict(
    company={"name": "Linear", "website": "https://linear.app"},
    competitors=[{"name": "Jira", "website": "https://www.atlassian.com/software/jira"},
                 {"name": "Asana", "website": "https://asana.com"}],
    recipient_email=MANAGER_B,
)


def all_mock_secrets() -> set[str]:
    return set(mock_google.GRANTS) | set(mock_google.ACCESS) | {mock_google.CLIENT_SECRET}


# ================================================================== OAuth connection


async def test_connect_gmail_stores_verified_sender_and_encrypted_tokens(client, customer_a, db_session):
    page = await connect_gmail(client, customer_a, GMAIL_A)
    assert page.status_code == 200 and 'data-status="connected"' in page.text
    assert GMAIL_A in page.text

    r = await client.get(f"{API}/email-connections", headers=customer_a["headers"])
    (conn,) = r.json()
    assert conn["status"] == "ACTIVE" and conn["sender_email"] == GMAIL_A and conn["provider"] == "GMAIL"
    assert "https://www.googleapis.com/auth/gmail.send" in conn["scopes"]
    for secret in all_mock_secrets():
        assert secret not in r.text and secret not in page.text

    row = (await db_session.execute(select(EmailConnection))).scalar_one()
    assert str(row.customer_id) == customer_a["id"]
    stored = row.encrypted_credentials
    for secret in all_mock_secrets():
        assert secret not in stored  # encrypted at rest
    plain = json.loads(CredentialCipher(get_settings().credentials_encryption_key.get_secret_value()).decrypt(stored))
    assert plain["refresh_token"] in mock_google.GRANTS


async def test_sender_is_the_account_actually_authorized_not_the_login_hint(client, customer_a):
    r = await client.post(f"{API}/email-connections/gmail/authorize", json={"login_hint": "hint@gmail.com"},
                          headers=customer_a["headers"])
    await follow_callback(client, await browser_consent(r.json()["authorization_url"], GMAIL_A))
    (conn,) = (await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json()
    assert conn["sender_email"] == GMAIL_A


async def test_authorization_url_uses_pkce_offline_access_and_fixed_redirect(client, customer_a):
    r = await client.post(f"{API}/email-connections/gmail/authorize", headers=customer_a["headers"])
    body = r.json()
    url = httpx.URL(body["authorization_url"])
    q = url.params
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) >= 43
    assert q["access_type"] == "offline" and q["response_type"] == "code"
    assert q["redirect_uri"] == get_settings().google_oauth_redirect_uri == body["redirect_uri"]
    assert "client_secret" not in str(url) and mock_google.CLIENT_SECRET not in str(url)
    assert set(q["scope"].split()) == {"openid", "https://www.googleapis.com/auth/userinfo.email",
                                       "https://www.googleapis.com/auth/gmail.send"}


async def test_authorize_requires_authentication(client):
    assert (await client.post(f"{API}/email-connections/gmail/authorize")).status_code == 401
    assert (await client.get(f"{API}/email-connections")).status_code == 401


async def test_state_is_single_use(client, customer_a):
    r = await client.post(f"{API}/email-connections/gmail/authorize", headers=customer_a["headers"])
    redirect = await browser_consent(r.json()["authorization_url"], GMAIL_A)
    assert (await follow_callback(client, redirect)).status_code == 200
    replay = await follow_callback(client, redirect)
    assert replay.status_code == 400 and 'data-error-code="oauth_invalid_state"' in replay.text


@pytest.mark.parametrize("query", ["code=x&state=forged-state", "code=x", "error=access_denied"])
async def test_unknown_or_missing_state_rejected(client, query):
    r = await client.get(f"{API}/email-connections/gmail/callback?{query}")
    assert r.status_code == 400 and 'data-error-code="oauth_invalid_state"' in r.text


async def test_expired_state_rejected(client, customer_a, db_session):
    r = await client.post(f"{API}/email-connections/gmail/authorize", headers=customer_a["headers"])
    await db_session.execute(update(OAuthState).values(expires_at=utcnow() - timedelta(seconds=1)))
    await db_session.commit()
    page = await follow_callback(client, await browser_consent(r.json()["authorization_url"], GMAIL_A))
    assert page.status_code == 400 and "oauth_invalid_state" in page.text
    assert (await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json() == []


async def test_state_binds_the_connection_to_the_initiating_customer(client, customer_a, customer_b):
    """The callback has no JWT: the stored state decides the owner, so B cannot hijack A's flow
    into B's account, and the connection never appears for anyone else."""
    r = await client.post(f"{API}/email-connections/gmail/authorize", headers=customer_a["headers"])
    await follow_callback(client, await browser_consent(r.json()["authorization_url"], GMAIL_A))
    assert len((await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json()) == 1
    assert (await client.get(f"{API}/email-connections", headers=customer_b["headers"])).json() == []


async def test_consent_denied(client, customer_a):
    page = await connect_gmail(client, customer_a, GMAIL_A, decision="deny")
    assert page.status_code == 400 and "oauth_access_denied" in page.text
    assert (await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json() == []


async def test_send_scope_unticked_is_rejected_and_grant_revoked(client, customer_a):
    page = await connect_gmail(client, customer_a, GMAIL_A,
                               drop_scopes=("https://www.googleapis.com/auth/gmail.send",))
    assert page.status_code == 400 and "gmail_scope_missing" in page.text
    assert all(g["revoked"] for g in mock_google.GRANTS.values())
    assert (await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json() == []


async def test_same_gmail_cannot_be_shared_between_customers(client, customer_a, customer_b, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    page = await connect_gmail(client, customer_b, GMAIL_A)
    assert page.status_code == 400 and "gmail_account_in_use" in page.text
    # A's connection keeps working (B's attempt must not revoke A's grant).
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 201 and r.json()["sender_email"] == GMAIL_A


async def test_gmail_not_configured_returns_503(app, client, customer_a):
    app.dependency_overrides[get_google_oauth_client] = lambda: None
    r = await client.post(f"{API}/email-connections/gmail/authorize", headers=customer_a["headers"])
    assert r.status_code == 503 and r.json()["error"]["code"] == "gmail_not_configured"


# ================================================================== delivery: A and B


async def test_each_customer_sends_from_own_gmail_to_own_recipient(client, customer_a, customer_b, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    await connect_gmail(client, customer_b, GMAIL_B)
    a_id = await completed_analysis(db_session, client, customer_a)
    b_id = await completed_analysis(db_session, client, customer_b, **PAYLOAD_B)

    ra = await client.post(f"{API}/analyses/{a_id}/send-email", json={"recipient_email": MANAGER_A},
                           headers=customer_a["headers"])
    rb = await client.post(f"{API}/analyses/{b_id}/send-email", headers=customer_b["headers"])  # default recipient
    assert ra.status_code == rb.status_code == 201, (ra.text, rb.text)
    da, db_ = ra.json(), rb.json()
    assert (da["status"], da["sender_email"], da["recipient_email"]) == ("SENT", GMAIL_A, MANAGER_A)
    assert (db_["status"], db_["sender_email"], db_["recipient_email"]) == ("SENT", GMAIL_B, MANAGER_B)

    # Provider-side evidence (mock outbox): who Gmail authenticated as, and where it went.
    outbox = {m["id"]: m for m in mock_google.OUTBOX}
    ma, mb = outbox[da["provider_message_id"]], outbox[db_["provider_message_id"]]
    assert (ma["authenticated_sender"], ma["from_header"], ma["to"]) == (GMAIL_A, GMAIL_A, MANAGER_A)
    assert (mb["authenticated_sender"], mb["from_header"], mb["to"]) == (GMAIL_B, GMAIL_B, MANAGER_B)
    assert ma["analysis_id"] == a_id and mb["analysis_id"] == b_id
    assert "Notion vs Coda and Confluence" in ma["subject"] and "Linear vs Jira and Asana" in mb["subject"]
    assert any(f.endswith(".md") for f in ma["attachments"])

    # Analysis status and delivery status are separate and both visible.
    status = (await client.get(f"{API}/analyses/{a_id}", headers=customer_a["headers"])).json()
    assert status["status"] == "COMPLETED" and status["email_delivery"]["status"] == "SENT"
    assert status["email_delivery"]["sender_email"] == GMAIL_A


@pytest.mark.parametrize("smuggled", [
    {"sender_email": GMAIL_B}, {"from": GMAIL_B}, {"email_connection_id": str(uuid.uuid4())},
    {"customer_id": str(uuid.uuid4())}, {"sender": GMAIL_B},
])
async def test_sender_cannot_be_chosen_by_request(client, customer_a, customer_b, db_session, smuggled):
    await connect_gmail(client, customer_a, GMAIL_A)
    await connect_gmail(client, customer_b, GMAIL_B)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email",
                          json={"recipient_email": MANAGER_A, **smuggled}, headers=customer_a["headers"])
    assert r.status_code == 422
    assert mock_google.OUTBOX == []


async def test_customer_cannot_send_another_customers_report(client, customer_a, customer_b, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    await connect_gmail(client, customer_b, GMAIL_B)
    b_id = await completed_analysis(db_session, client, customer_b, **PAYLOAD_B)
    for path in (f"/analyses/{b_id}/send-email", f"/analyses/{b_id}/email-deliveries"):
        method = client.post if path.endswith("send-email") else client.get
        r = await method(f"{API}{path}", headers=customer_a["headers"])
        assert r.status_code == 404 and r.json()["error"]["code"] == "analysis_not_found"
    assert mock_google.OUTBOX == []


async def test_customer_cannot_use_another_customers_gmail(client, customer_a, customer_b, db_session):
    """A has no Gmail connected; B does. A's send must not fall back to B's (or any shared) sender."""
    await connect_gmail(client, customer_b, GMAIL_B)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_not_connected"
    assert mock_google.OUTBOX == []
    assert (await db_session.execute(select(EmailDelivery))).scalars().all() == []


async def test_recipient_must_differ_from_sender(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email", json={"recipient_email": GMAIL_A.upper()},
                          headers=customer_a["headers"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "recipient_equals_sender"


async def test_report_must_be_completed(client, customer_a):
    await connect_gmail(client, customer_a, GMAIL_A)
    r = await client.post(f"{API}/analyses", json=analysis_payload(), headers=customer_a["headers"])
    send = await client.post(f"{API}/analyses/{r.json()['id']}/send-email", headers=customer_a["headers"])
    assert send.status_code == 409 and send.json()["error"]["code"] == "report_not_ready"


async def test_invalid_recipient_payload(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email", json={"recipient_email": "not-an-email"},
                          headers=customer_a["headers"])
    assert r.status_code == 422


# ================================================================== tokens: refresh / revoke


async def test_expired_access_token_is_refreshed_transparently(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    before = (await db_session.execute(select(EmailConnection))).scalar_one().token_expires_at
    # Token expired on Google's side and in our records.
    mock_google.ACCESS.update({k: {**v, "expires_at": 0} for k, v in mock_google.ACCESS.items()})
    await db_session.execute(update(EmailConnection).values(token_expires_at=utcnow() - timedelta(minutes=1)))
    await db_session.commit()
    old_access = set(mock_google.ACCESS)

    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 201 and r.json()["status"] == "SENT"
    assert set(mock_google.ACCESS) - old_access, "a new access token was issued"
    db_session.expire_all()
    after = (await db_session.execute(select(EmailConnection))).scalar_one().token_expires_at
    assert after > (before if before.tzinfo else before)


async def test_token_rejected_by_gmail_triggers_one_refresh_and_retry(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    # Our record says valid, Google says expired -> 401 -> refresh -> retry succeeds.
    mock_google.ACCESS.update({k: {**v, "expires_at": 0} for k, v in mock_google.ACCESS.items()})
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 201 and r.json()["status"] == "SENT"


async def test_revoked_authorization_fails_delivery_and_requires_reconnect(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    await google_client().post(f"/mock/accounts/{GMAIL_A}/revoke")  # user removed access in Google

    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 502
    err = r.json()["error"]
    assert err["code"] == "email_delivery_failed"
    delivery = err["details"]["delivery"]
    assert delivery["status"] == "FAILED" and delivery["error"]["code"] == "gmail_auth_revoked"
    assert delivery["sent_at"] is None and delivery["provider_message_id"] is None

    (conn,) = (await client.get(f"{API}/email-connections", headers=customer_a["headers"])).json()
    assert conn["status"] == "ERROR" and conn["last_error_code"] == "gmail_auth_revoked"
    row = (await db_session.execute(select(EmailConnection))).scalar_one()
    assert row.encrypted_credentials is None  # dead grant wiped

    again = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert again.status_code == 409 and again.json()["error"]["code"] == "email_connection_invalid"

    status = (await client.get(f"{API}/analyses/{a_id}", headers=customer_a["headers"])).json()
    assert status["status"] == "COMPLETED" and status["email_delivery"]["status"] == "FAILED"

    # Reconnecting restores sending.
    await connect_gmail(client, customer_a, GMAIL_A)
    ok = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert ok.status_code == 201
    assert mock_google.OUTBOX and all(m["authenticated_sender"] == GMAIL_A for m in mock_google.OUTBOX)


async def test_disconnect_revokes_at_google_and_wipes_tokens(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.delete(f"{API}/email-connections/gmail", headers=customer_a["headers"])
    assert r.status_code == 200
    assert r.json() == {"provider": "GMAIL", "sender_email": GMAIL_A, "status": "REVOKED", "provider_revoked": True}
    assert all(g["revoked"] for g in mock_google.GRANTS.values())
    row = (await db_session.execute(select(EmailConnection))).scalar_one()
    assert row.encrypted_credentials is None and row.revoked_at is not None

    send = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert send.status_code == 409 and send.json()["error"]["code"] == "email_not_connected"
    assert (await client.delete(f"{API}/email-connections/gmail", headers=customer_a["headers"])).status_code == 404


# ================================================================== delivery failures


async def test_rejected_recipient_is_failed_not_sent(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    r = await client.post(f"{API}/analyses/{a_id}/send-email", json={"recipient_email": "someone@reject.example"},
                          headers=customer_a["headers"])
    assert r.status_code == 502
    d = r.json()["error"]["details"]["delivery"]
    assert d["status"] == "FAILED" and d["error"]["code"] == "gmail_rejected"
    assert mock_google.OUTBOX == []


async def test_gmail_outage_is_failed_not_sent(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    await google_client().post("/mock/fail-next?status=503&count=1")
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 502
    assert r.json()["error"]["details"]["delivery"]["error"]["code"] == "gmail_unavailable"
    rows = (await db_session.execute(select(EmailDelivery))).scalars().all()
    assert [r.status for r in rows] == [EmailDeliveryStatus.FAILED]


async def test_gmail_timeout_is_failed_with_unknown_outcome(app, client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)

    def timeout(request):
        raise httpx.ReadTimeout("no response", request=request)

    app.dependency_overrides[get_email_sender] = lambda: GmailSender(
        get_settings(), client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout)))
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    d = r.json()["error"]["details"]["delivery"]
    assert r.status_code == 502 and d["status"] == "FAILED" and d["error"]["code"] == "gmail_timeout"


async def test_delivery_history_and_in_progress_guard(client, customer_a, db_session):
    await connect_gmail(client, customer_a, GMAIL_A)
    a_id = await completed_analysis(db_session, client, customer_a)
    await google_client().post("/mock/fail-next?status=503&count=1")
    await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])  # FAILED
    await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])  # SENT
    hist = (await client.get(f"{API}/analyses/{a_id}/email-deliveries", headers=customer_a["headers"])).json()
    assert [h["status"] for h in hist] == ["SENT", "FAILED"]

    db_session.add(EmailDelivery(analysis_id=uuid.UUID(a_id), customer_id=uuid.UUID(customer_a["id"]),
                                 sender_email=GMAIL_A, recipient_email=MANAGER_A, status=EmailDeliveryStatus.SENDING))
    await db_session.commit()
    r = await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "delivery_in_progress"


async def test_watchdog_fails_stuck_delivery(client, customer_a, db_session):
    a_id = await completed_analysis(db_session, client, customer_a)
    db_session.add(EmailDelivery(analysis_id=uuid.UUID(a_id), customer_id=uuid.UUID(customer_a["id"]),
                                 sender_email=GMAIL_A, recipient_email=MANAGER_A, status=EmailDeliveryStatus.SENDING,
                                 created_at=utcnow() - timedelta(hours=1)))
    await db_session.commit()
    assert await EmailDeliveryService(db_session, get_settings(), None, None).fail_stuck_deliveries() == 1
    row = (await db_session.execute(select(EmailDelivery))).scalar_one()
    assert row.status == EmailDeliveryStatus.FAILED and row.error_code == "delivery_outcome_unknown"
    assert row.sent_at is None


# ================================================================== no credential leakage


async def test_no_tokens_or_client_secret_in_responses_or_logs(client, customer_a, db_session, caplog):
    caplog.set_level(logging.DEBUG)
    bodies = [(await connect_gmail(client, customer_a, GMAIL_A)).text]
    a_id = await completed_analysis(db_session, client, customer_a)
    mock_google.ACCESS.update({k: {**v, "expires_at": 0} for k, v in mock_google.ACCESS.items()})  # force refresh
    bodies.append((await client.post(f"{API}/analyses/{a_id}/send-email", headers=customer_a["headers"])).text)
    bodies.append((await client.get(f"{API}/email-connections", headers=customer_a["headers"])).text)
    bodies.append((await client.get(f"{API}/analyses/{a_id}", headers=customer_a["headers"])).text)
    bodies.append((await client.get(f"{API}/analyses/{a_id}/email-deliveries", headers=customer_a["headers"])).text)
    bodies.append((await client.delete(f"{API}/email-connections/gmail", headers=customer_a["headers"])).text)

    secrets_ = all_mock_secrets()
    assert len(secrets_) >= 3
    logs = caplog.text
    for secret in secrets_:
        assert secret not in logs, "token/secret leaked into logs"
        assert all(secret not in b for b in bodies), "token/secret leaked into an API response"
