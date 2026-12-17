from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.api.deps import get_dispatcher
from app.integrations.workflow.base import DispatchResult
from app.models import (
    AnalysisReport,
    AnalysisRequest,
    AnalysisStatus,
    EmailConnection,
    EmailConnectionStatus,
    EmailDelivery,
    EmailDeliveryStatus,
    EmailProvider,
    WorkflowExecution,
    WorkflowExecutionStatus,
)
from app.services.status import transition
from app.utils.time import utcnow
from tests.conftest import API, analysis_payload


async def _create(client, customer, **overrides) -> dict:
    r = await client.post(
        f"{API}/analyses", json=analysis_payload(**overrides), headers=customer["headers"]
    )
    assert r.status_code == 202, r.text
    return r.json()


async def _complete_with_report(db_session, analysis_id: str) -> None:
    analysis = await db_session.get(AnalysisRequest, uuid.UUID(analysis_id))
    transition(analysis, AnalysisStatus.RUNNING)
    transition(analysis, AnalysisStatus.COMPLETED)
    db_session.add(
        AnalysisReport(
            analysis_id=analysis.id,
            customer_id=analysis.customer_id,
            structured_data={"executive_summary": "Summary"},
            markdown_content="# Report\n\nSummary",
            sources=[{"url": "https://coda.io/pricing", "title": "Coda pricing"}],
            llm_provider="anthropic",
            llm_model="test-model",
        )
    )
    await db_session.commit()


# --------------------------------------------------------------------------- create


async def test_create_returns_queued_analysis(client, customer_a):
    body = await _create(client, customer_a)
    assert body["status"] == "QUEUED"
    assert body["company"]["name"] == "Notion"
    assert [c["name"] for c in body["competitors"]] == ["Coda", "Confluence"]
    assert body["priorities"] == ["pricing", "features"]
    assert body["recipient_email"] == "manager.a@example.com"
    assert body["error"] is None
    assert body["report_available"] is False
    assert body["email_delivery"]["status"] == "NOT_REQUESTED"
    assert body["links"]["report"] == f"{API}/analyses/{body['id']}/report"


async def test_create_persists_owner_from_token(client, customer_a, db_session):
    body = await _create(client, customer_a)
    row = await db_session.get(AnalysisRequest, uuid.UUID(body["id"]))
    assert str(row.customer_id) == customer_a["id"]


async def test_create_rejects_spoofed_customer_id(client, customer_a, customer_b):
    r = await client.post(
        f"{API}/analyses",
        json=analysis_payload(customer_id=customer_b["id"]),
        headers=customer_a["headers"],
    )
    assert r.status_code == 422
    assert r.json()["error"]["details"][0]["loc"] == ["body", "customer_id"]


async def test_create_requires_authentication(client):
    r = await client.post(f"{API}/analyses", json=analysis_payload())
    assert r.status_code == 401


async def test_create_validation_error_shape(client, customer_a):
    r = await client.post(
        f"{API}/analyses",
        json=analysis_payload(competitors=[{"name": "Only one", "website": "https://one.io"}]),
        headers=customer_a["headers"],
    )
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert err["request_id"]


async def test_recipient_must_differ_from_connected_sender(client, customer_a, db_session):
    db_session.add(
        EmailConnection(
            customer_id=uuid.UUID(customer_a["id"]),
            provider=EmailProvider.GMAIL,
            sender_email="customer.a.sender@gmail.com",
            status=EmailConnectionStatus.ACTIVE,
        )
    )
    await db_session.commit()
    r = await client.post(
        f"{API}/analyses",
        json=analysis_payload(recipient_email="Customer.A.Sender@gmail.com"),
        headers=customer_a["headers"],
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "recipient_equals_sender"

    ok = await client.post(
        f"{API}/analyses", json=analysis_payload(), headers=customer_a["headers"]
    )
    assert ok.status_code == 202


# ----------------------------------------------------------------------- get / list


async def test_get_analysis(client, customer_a):
    created = await _create(client, customer_a)
    r = await client.get(f"{API}/analyses/{created['id']}", headers=customer_a["headers"])
    assert r.status_code == 200
    assert r.json()["id"] == created["id"]
    assert r.json()["status"] == "QUEUED"


async def test_get_unknown_analysis_404(client, customer_a):
    r = await client.get(f"{API}/analyses/{uuid.uuid4()}", headers=customer_a["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "analysis_not_found"


async def test_get_invalid_uuid_422(client, customer_a):
    r = await client.get(f"{API}/analyses/not-a-uuid", headers=customer_a["headers"])
    assert r.status_code == 422


async def test_list_pagination_and_ordering(client, customer_a):
    ids = [
        (await _create(client, customer_a, recipient_email=f"m{i}@example.com"))["id"]
        for i in range(3)
    ]
    r = await client.get(f"{API}/analyses?limit=2&offset=0", headers=customer_a["headers"])
    assert r.status_code == 200
    page = r.json()
    assert page["total"] == 3 and page["limit"] == 2 and len(page["items"]) == 2
    r2 = await client.get(f"{API}/analyses?limit=2&offset=2", headers=customer_a["headers"])
    all_ids = [i["id"] for i in page["items"]] + [i["id"] for i in r2.json()["items"]]
    assert set(all_ids) == set(ids)
    assert page["items"][0]["email_delivery_status"] == "NOT_REQUESTED"


async def test_list_status_filter(client, customer_a, db_session):
    first = await _create(client, customer_a)
    await _create(client, customer_a)
    await _complete_with_report(db_session, first["id"])

    r = await client.get(f"{API}/analyses?status=COMPLETED", headers=customer_a["headers"])
    assert [i["id"] for i in r.json()["items"]] == [first["id"]]
    r = await client.get(f"{API}/analyses?status=QUEUED", headers=customer_a["headers"])
    assert r.json()["total"] == 1


async def test_list_rejects_out_of_range_limit(client, customer_a):
    r = await client.get(f"{API}/analyses?limit=1000", headers=customer_a["headers"])
    assert r.status_code == 422


# --------------------------------------------------------------------------- report


async def test_report_not_ready_while_queued(client, customer_a):
    created = await _create(client, customer_a)
    r = await client.get(f"{API}/analyses/{created['id']}/report", headers=customer_a["headers"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "report_not_ready"
    assert r.json()["error"]["details"]["status"] == "QUEUED"


async def test_report_available_when_completed(client, customer_a, db_session):
    created = await _create(client, customer_a)
    await _complete_with_report(db_session, created["id"])

    status = await client.get(f"{API}/analyses/{created['id']}", headers=customer_a["headers"])
    assert status.json()["status"] == "COMPLETED"
    assert status.json()["report_available"] is True

    r = await client.get(f"{API}/analyses/{created['id']}/report", headers=customer_a["headers"])
    assert r.status_code == 200
    body = r.json()
    assert body["analysis_id"] == created["id"]
    assert body["structured_data"]["executive_summary"] == "Summary"
    assert body["sources"][0]["url"] == "https://coda.io/pricing"

    md = await client.get(
        f"{API}/analyses/{created['id']}/report?format=markdown", headers=customer_a["headers"]
    )
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert md.text.startswith("# Report")


async def test_report_of_failed_analysis_explains_failure(client, customer_a, db_session):
    created = await _create(client, customer_a)
    analysis = await db_session.get(AnalysisRequest, uuid.UUID(created["id"]))
    transition(analysis, AnalysisStatus.FAILED, error_code="llm_unavailable",
               error_message="The LLM provider is unavailable.")
    await db_session.commit()

    r = await client.get(f"{API}/analyses/{created['id']}/report", headers=customer_a["headers"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "analysis_failed"
    assert r.json()["error"]["details"]["error_code"] == "llm_unavailable"

    s = await client.get(f"{API}/analyses/{created['id']}", headers=customer_a["headers"])
    assert s.json()["status"] == "FAILED"
    assert s.json()["error"] == {"code": "llm_unavailable", "message": "The LLM provider is unavailable."}


# ------------------------------------------------- analysis vs email delivery status


async def test_analysis_and_email_delivery_status_are_independent(client, customer_a, db_session):
    created = await _create(client, customer_a)
    await _complete_with_report(db_session, created["id"])
    db_session.add(
        EmailDelivery(
            analysis_id=uuid.UUID(created["id"]),
            customer_id=uuid.UUID(customer_a["id"]),
            sender_email="customer.a.sender@gmail.com",
            recipient_email="manager.a@example.com",
            status=EmailDeliveryStatus.FAILED,
            error_code="email_auth_failed",
            error_message="Gmail authorisation was revoked.",
        )
    )
    await db_session.commit()

    r = await client.get(f"{API}/analyses/{created['id']}", headers=customer_a["headers"])
    body = r.json()
    assert body["status"] == "COMPLETED"
    assert body["email_delivery"]["status"] == "FAILED"
    assert body["email_delivery"]["sent_at"] is None
    assert body["email_delivery"]["error"]["code"] == "email_auth_failed"

    listing = await client.get(f"{API}/analyses", headers=customer_a["headers"])
    item = listing.json()["items"][0]
    assert item["status"] == "COMPLETED" and item["email_delivery_status"] == "FAILED"


# ------------------------------------------------------------------ customer isolation


async def test_customer_cannot_read_another_customers_analysis(
    client, customer_a, customer_b, db_session
):
    a_analysis = await _create(client, customer_a)
    await _complete_with_report(db_session, a_analysis["id"])
    b_analysis = await _create(
        client,
        customer_b,
        company={"name": "Linear", "website": "https://linear.app"},
        competitors=[
            {"name": "Jira", "website": "https://www.atlassian.com/software/jira"},
            {"name": "Asana", "website": "https://asana.com"},
        ],
        recipient_email="manager.b@example.com",
    )

    # B cannot see A's analysis or report: indistinguishable from "does not exist".
    for path in (f"/analyses/{a_analysis['id']}", f"/analyses/{a_analysis['id']}/report"):
        r = await client.get(f"{API}{path}", headers=customer_b["headers"])
        assert r.status_code == 404, path

    # Listings only contain the caller's own analyses.
    a_list = (await client.get(f"{API}/analyses", headers=customer_a["headers"])).json()
    b_list = (await client.get(f"{API}/analyses", headers=customer_b["headers"])).json()
    assert [i["id"] for i in a_list["items"]] == [a_analysis["id"]]
    assert [i["id"] for i in b_list["items"]] == [b_analysis["id"]]

    # A still sees its own report.
    r = await client.get(f"{API}/analyses/{a_analysis['id']}/report", headers=customer_a["headers"])
    assert r.status_code == 200


async def test_recipient_check_uses_only_callers_connection(
    client, customer_a, customer_b, db_session
):
    """B's connected sender address does not affect A's request validation (and vice versa)."""
    db_session.add(
        EmailConnection(
            customer_id=uuid.UUID(customer_b["id"]),
            provider=EmailProvider.GMAIL,
            sender_email="customer.b.sender@gmail.com",
            status=EmailConnectionStatus.ACTIVE,
        )
    )
    await db_session.commit()
    r = await client.post(
        f"{API}/analyses",
        json=analysis_payload(recipient_email="customer.b.sender@gmail.com"),
        headers=customer_a["headers"],
    )
    assert r.status_code == 202


# ---------------------------------------------------------- workflow dispatcher seam


class _AcceptingDispatcher:
    name = "fake-accepting"

    def __init__(self):
        self.requests = []

    async def dispatch(self, request):
        self.requests.append(request)
        return DispatchResult(accepted=True, external_execution_id="exec-1")


class _RejectingDispatcher:
    name = "fake-rejecting"

    async def dispatch(self, request):
        return DispatchResult(
            accepted=False,
            error_code="workflow_unavailable",
            error_message="The analysis workflow is unavailable.",
        )


class _ExplodingDispatcher:
    name = "fake-exploding"

    async def dispatch(self, request):
        raise RuntimeError("connection refused to http://internal-host:5678 with token=SECRET")


@pytest.fixture
def override_dispatcher(app):
    def _set(dispatcher):
        app.dependency_overrides[get_dispatcher] = lambda: dispatcher

    yield _set
    app.dependency_overrides.pop(get_dispatcher, None)


async def _status(client, customer, analysis_id) -> dict:
    r = await client.get(f"{API}/analyses/{analysis_id}", headers=customer["headers"])
    assert r.status_code == 200
    return r.json()


async def test_create_returns_queued_then_background_dispatch_moves_to_running(
    client, customer_a, override_dispatcher, db_session
):
    dispatcher = _AcceptingDispatcher()
    override_dispatcher(dispatcher)
    body = await _create(client, customer_a)
    assert body["status"] == "QUEUED"  # response is sent before the workflow is triggered

    after = await _status(client, customer_a, body["id"])
    assert after["status"] == "RUNNING" and after["started_at"] is not None

    # The payload sent to the workflow carries the analysis input but no owner identity/secrets.
    (request,) = dispatcher.requests
    assert str(request.analysis_id) == body["id"]
    assert request.payload["company"]["name"] == "Notion"
    assert [c["name"] for c in request.payload["competitors"]] == ["Coda", "Confluence"]
    assert "customer_id" not in request.payload and "recipient_email" not in request.payload

    execution = (await db_session.execute(select(WorkflowExecution))).scalar_one()
    assert execution.status == WorkflowExecutionStatus.TRIGGERED
    assert execution.external_execution_id == "exec-1"
    assert str(execution.customer_id) == customer_a["id"]


async def test_rejected_dispatch_marks_failed_with_safe_error(
    client, customer_a, override_dispatcher
):
    override_dispatcher(_RejectingDispatcher())
    body = await _create(client, customer_a)
    after = await _status(client, customer_a, body["id"])
    assert after["status"] == "FAILED"
    assert after["error"]["code"] == "workflow_unavailable"


async def test_dispatcher_exception_does_not_leak_internals(
    client, customer_a, override_dispatcher, db_session
):
    override_dispatcher(_ExplodingDispatcher())
    body = await _create(client, customer_a)
    after = await _status(client, customer_a, body["id"])
    assert after["status"] == "FAILED"
    assert after["error"]["code"] == "workflow_dispatch_error"
    assert "SECRET" not in str(after) and "internal-host" not in str(after)
    rows = (await db_session.execute(select(AnalysisRequest))).scalars().all()
    assert len(rows) == 1 and rows[0].status == AnalysisStatus.FAILED


async def test_deferred_backend_keeps_analysis_queued(client, customer_a, db_session):
    body = await _create(client, customer_a)
    assert (await _status(client, customer_a, body["id"]))["status"] == "QUEUED"
    assert (await db_session.execute(select(WorkflowExecution))).scalars().all() == []


async def test_health(client):
    assert (await client.get(f"{API}/health/live")).json() == {"status": "ok"}
    r = await client.get(f"{API}/health/ready")
    assert r.status_code == 200 and r.json()["database"] == "up"


async def test_openapi_documents_bearer_auth(client):
    spec = (await client.get(f"{API}/openapi.json")).json()
    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    assert f"{API}/analyses/{{analysis_id}}/report" in spec["paths"]


def test_utcnow_is_timezone_aware():
    assert utcnow().tzinfo is not None
