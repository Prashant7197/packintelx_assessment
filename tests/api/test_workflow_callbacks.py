"""End-to-end backend flow: submit -> dispatch (fake n8n) -> signed callback -> stored report."""

from __future__ import annotations

import json
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.api.deps import get_dispatcher
from app.core.config import get_settings
from app.integrations.workflow.signing import sign
from app.integrations.workflow.base import DispatchResult
from app.models import AnalysisReport, AnalysisRequest, WorkflowExecution, WorkflowExecutionStatus
from app.models.enums import AnalysisStatus
from app.services.workflow_service import WorkflowService
from app.utils.time import utcnow
from tests import factories
from tests.conftest import API, analysis_payload

CALLBACK = f"{API}/workflows/n8n/callback"
SECRET = get_settings().packintel_workflow_secret.get_secret_value()

PAYLOAD_B = dict(
    company={"name": "Linear", "website": "https://linear.app", "description": "Issue tracking"},
    competitors=[
        {"name": "Jira", "website": "https://www.atlassian.com/software/jira"},
        {"name": "Asana", "website": "https://asana.com"},
    ],
    priorities=["features", "positioning"],
    recipient_email="manager.b@example.com",
)


class RecordingWorkflow:
    """Stands in for the n8n webhook: accepts every job and remembers what it was sent."""

    name = "fake-n8n"

    def __init__(self) -> None:
        self.jobs: list = []

    async def dispatch(self, request):
        self.jobs.append(request)
        return DispatchResult(accepted=True, external_execution_id=str(len(self.jobs)))


@pytest.fixture
def workflow(app):
    wf = RecordingWorkflow()
    app.dependency_overrides[get_dispatcher] = lambda: wf
    yield wf
    app.dependency_overrides.pop(get_dispatcher, None)


async def _submit(client, customer, **overrides) -> dict:
    r = await client.post(f"{API}/analyses", json=analysis_payload(**overrides), headers=customer["headers"])
    assert r.status_code == 202, r.text
    return r.json()


async def _post_callback(client, payload: dict, *, secret: str = SECRET, now: int | None = None):
    body, headers = factories.signed(payload, secret, now=now)
    return await client.post(CALLBACK, content=body, headers=headers)


def _job_payload(job, **kw) -> dict:
    p = job.payload
    return factories.callback_payload(
        p["analysis_id"], p["execution_id"],
        **({"report_data": factories.report(p["company"]["name"], *(c["name"] for c in p["competitors"])),
            "evidence_data": factories.evidence(p["company"]["name"], *(c["name"] for c in p["competitors"]))}
           | kw),
    )


# ------------------------------------------------------------------ happy path, A and B


async def test_two_customers_same_workflow_separate_reports(client, customer_a, customer_b, workflow, db_session):
    a = await _submit(client, customer_a)
    b = await _submit(client, customer_b, **PAYLOAD_B)

    # Both went through the same dispatcher/workflow with their own inputs.
    assert [j.payload["company"]["name"] for j in workflow.jobs] == ["Notion", "Linear"]
    for analysis, customer in ((a, customer_a), (b, customer_b)):
        r = await client.get(f"{API}/analyses/{analysis['id']}", headers=customer["headers"])
        assert r.json()["status"] == "RUNNING"

    # n8n reports back (B finishes first).
    for job in reversed(workflow.jobs):
        r = await _post_callback(client, _job_payload(job))
        assert r.status_code == 200 and r.json()["result"] == "accepted", r.text

    report_a = (await client.get(f"{API}/analyses/{a['id']}/report", headers=customer_a["headers"])).json()
    report_b = (await client.get(f"{API}/analyses/{b['id']}/report", headers=customer_b["headers"])).json()
    assert report_a["structured_data"]["company_profile"]["name"] == "Notion"
    assert report_b["structured_data"]["company_profile"]["name"] == "Linear"
    assert [p["name"] for p in report_b["structured_data"]["competitor_profiles"]] == ["Jira", "Asana"]
    assert report_a["sources"][1]["url"] == "https://www.notion.com/pricing"
    assert report_a["llm_provider"] == "google-gemini"
    assert report_a["report_metadata"]["evidence_count"] == 4
    assert report_a["report_metadata"]["quality"]["dropped_facts"] == 0

    # Ownership is taken from the stored analysis, so each report belongs to its own customer.
    rows = (await db_session.execute(select(AnalysisReport))).scalars().all()
    owners = {str(r.analysis_id): str(r.customer_id) for r in rows}
    assert owners == {a["id"]: customer_a["id"], b["id"]: customer_b["id"]}

    # Cross-customer access is impossible.
    assert (await client.get(f"{API}/analyses/{b['id']}/report", headers=customer_a["headers"])).status_code == 404
    assert (await client.get(f"{API}/analyses/{a['id']}/report", headers=customer_b["headers"])).status_code == 404

    status_a = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status_a["status"] == "COMPLETED" and status_a["report_available"] is True
    assert status_a["email_delivery"]["status"] == "NOT_REQUESTED"  # report generation != delivery


async def test_report_formats(client, customer_a, workflow):
    a = await _submit(client, customer_a)
    await _post_callback(client, _job_payload(workflow.jobs[0]))
    md = await client.get(f"{API}/analyses/{a['id']}/report?format=markdown", headers=customer_a["headers"])
    assert md.headers["content-type"].startswith("text/markdown")
    assert "# Competitive Analysis: Notion vs Coda and Confluence" in md.text
    assert "https://www.notion.com/pricing" in md.text
    html = await client.get(f"{API}/analyses/{a['id']}/report?format=html", headers=customer_a["headers"])
    assert html.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in html.headers["content-security-policy"]
    assert "<h2>1. Executive summary</h2>" in html.text


# ------------------------------------------------------------------ idempotency / security


async def test_duplicate_callback_is_ignored(client, customer_a, workflow, db_session):
    await _submit(client, customer_a)
    payload = _job_payload(workflow.jobs[0])
    assert (await _post_callback(client, payload)).json()["result"] == "accepted"
    second = await _post_callback(client, payload)
    assert second.status_code == 200 and second.json()["result"] == "duplicate_ignored"
    # A late "failed" callback cannot overwrite the completed result either.
    late_fail = factories.callback_payload(payload["analysis_id"], payload["execution_id"], status="failed",
                                           error={"code": "llm_unavailable", "message": "x"})
    assert (await _post_callback(client, late_fail)).json()["result"] == "duplicate_ignored"

    assert len((await db_session.execute(select(AnalysisReport))).scalars().all()) == 1
    execution = (await db_session.execute(select(WorkflowExecution))).scalar_one()
    assert execution.status == WorkflowExecutionStatus.SUCCEEDED and execution.duplicate_callbacks == 2


async def test_forged_signature_rejected(client, customer_a, workflow):
    a = await _submit(client, customer_a)
    r = await _post_callback(client, _job_payload(workflow.jobs[0]), secret="attacker-secret-" + "x" * 30)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_signature"
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "RUNNING"


async def test_unsigned_and_replayed_callbacks_rejected(client, customer_a, workflow):
    await _submit(client, customer_a)
    payload = _job_payload(workflow.jobs[0])
    r = await client.post(CALLBACK, json=payload)
    assert r.status_code == 401
    r = await _post_callback(client, payload, now=int(time.time()) - 3600)
    assert r.status_code == 401


async def test_tampered_body_rejected(client, customer_a, workflow):
    await _submit(client, customer_a)
    body, headers = factories.signed(_job_payload(workflow.jobs[0]), SECRET)
    r = await client.post(CALLBACK, content=body.replace(b"Notion", b"Evilco"), headers=headers)
    assert r.status_code == 401


async def test_callback_cannot_be_cross_wired_to_another_analysis(client, customer_a, customer_b, workflow):
    await _submit(client, customer_a)
    b = await _submit(client, customer_b, **PAYLOAD_B)
    job_a = workflow.jobs[0]
    # Valid signature, but A's execution id paired with B's analysis id -> unknown pair.
    payload = factories.callback_payload(b["id"], job_a.payload["execution_id"])
    r = await _post_callback(client, payload)
    assert r.status_code == 404 and r.json()["error"]["code"] == "execution_not_found"
    status_b = (await client.get(f"{API}/analyses/{b['id']}", headers=customer_b["headers"])).json()
    assert status_b["status"] == "RUNNING"


async def test_malformed_callback_422(client, customer_a, workflow):
    await _submit(client, customer_a)
    r = await _post_callback(client, {"analysis_id": "nope", "status": "completed"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_callback"


# ------------------------------------------------------------------ failures


async def test_llm_failure_marks_analysis_failed(client, customer_a, workflow, db_session):
    a = await _submit(client, customer_a)
    job = workflow.jobs[0]
    payload = factories.callback_payload(
        job.payload["analysis_id"], job.payload["execution_id"], status="failed",
        error={"code": "llm_unavailable", "message": "The LLM provider request failed: 503", "stage": "llm"},
    )
    r = await _post_callback(client, payload)
    assert r.json() == {"result": "accepted", "analysis_status": "FAILED", "detail": None}

    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "FAILED"
    assert status["error"]["code"] == "llm_unavailable"
    assert status["email_delivery"]["status"] == "NOT_REQUESTED"
    report = await client.get(f"{API}/analyses/{a['id']}/report", headers=customer_a["headers"])
    assert report.status_code == 409 and report.json()["error"]["code"] == "analysis_failed"
    execution = (await db_session.execute(select(WorkflowExecution))).scalar_one()
    assert execution.status == WorkflowExecutionStatus.FAILED and execution.error_code == "llm_unavailable"


async def test_research_failure_marks_analysis_failed(client, customer_a, workflow):
    a = await _submit(client, customer_a)
    job = workflow.jobs[0]
    payload = factories.callback_payload(
        job.payload["analysis_id"], job.payload["execution_id"], status="failed", evidence_data=[],
        error={"code": "research_failed", "message": "No public information could be collected."},
    )
    await _post_callback(client, payload)
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "FAILED" and status["error"]["code"] == "research_failed"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(report={"executive_summary": "not an object"}),
        lambda p: p.update(report=None),
        lambda p: p.update(evidence=[]),
    ],
    ids=["schema-invalid", "missing-report", "no-evidence"],
)
async def test_invalid_report_is_rejected_and_analysis_failed(client, customer_a, workflow, mutate):
    a = await _submit(client, customer_a)
    payload = _job_payload(workflow.jobs[0])
    mutate(payload)
    r = await _post_callback(client, payload)
    assert r.status_code == 200 and r.json()["result"] == "report_rejected"
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "FAILED" and status["error"]["code"] == "report_validation_failed"


async def test_callback_racing_ahead_of_dispatch_bookkeeping(client, customer_a, db_session):
    """n8n can call back before the backend records the dispatch; the result must still stick.

    (Deferred backend here, so the analysis is still QUEUED with a PENDING execution.)
    """

    a = await _submit(client, customer_a)
    analysis = await db_session.get(AnalysisRequest, uuid.UUID(a["id"]))
    execution = WorkflowExecution(
        analysis_id=analysis.id, customer_id=analysis.customer_id, workflow_name="competitive-analysis",
        status=WorkflowExecutionStatus.PENDING,
    )
    db_session.add(execution)
    await db_session.commit()

    r = await _post_callback(client, factories.callback_payload(a["id"], execution.id))
    assert r.json()["result"] == "accepted"
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "COMPLETED" and status["started_at"] is not None


# ------------------------------------------------------------------ watchdog


async def test_watchdog_fails_stale_runs(client, customer_a, workflow, db_session):
    a = await _submit(client, customer_a)
    long_ago = utcnow() - timedelta(hours=2)
    await db_session.execute(update(WorkflowExecution).values(triggered_at=long_ago, created_at=long_ago))
    await db_session.commit()

    fresh = await _submit(client, customer_a, recipient_email="other@example.com")

    failed = await WorkflowService(db_session, get_settings()).fail_stale_runs()
    assert failed == 1
    stale = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert stale["status"] == "FAILED" and stale["error"]["code"] == "workflow_timeout"
    still = (await client.get(f"{API}/analyses/{fresh['id']}", headers=customer_a["headers"])).json()
    assert still["status"] == "RUNNING"

    # A callback arriving after the timeout is acknowledged but does not resurrect the run.
    r = await _post_callback(client, _job_payload(workflow.jobs[0]))
    assert r.json()["result"] == "duplicate_ignored"


async def test_watchdog_fails_never_dispatched_analysis(client, customer_a, db_session):
    a = await _submit(client, customer_a)  # deferred backend: stays QUEUED
    await db_session.execute(
        update(AnalysisRequest).values(created_at=utcnow() - timedelta(hours=2))
    )
    await db_session.commit()
    assert await WorkflowService(db_session, get_settings()).fail_stale_runs() == 1
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "FAILED" and status["error"]["code"] == "dispatch_timeout"
    assert AnalysisStatus(status["status"]) == AnalysisStatus.FAILED


# ------------------------------------------------------------------ n8n error workflow


async def _post_error(client, notice: dict, secret: str = SECRET):
    body = json.dumps(notice).encode()
    headers = {"Content-Type": "application/json", **sign(secret, "error", body)}
    return await client.post(f"{API}/workflows/n8n/error", content=body, headers=headers)


async def test_workflow_crash_notice_fails_analysis_immediately(client, customer_a, workflow):
    a = await _submit(client, customer_a)  # fake n8n returned execution id "1"
    r = await _post_error(client, {"n8n_execution_id": "1", "failed_node": "Crawl Official Website",
                                   "message": "ReferenceError: internal detail at /usr/lib/x.js"})
    assert r.status_code == 200 and r.json()["result"] == "accepted"
    status = (await client.get(f"{API}/analyses/{a['id']}", headers=customer_a["headers"])).json()
    assert status["status"] == "FAILED"
    assert status["error"]["code"] == "workflow_error"
    assert "Crawl Official Website" in status["error"]["message"]
    assert "ReferenceError" not in status["error"]["message"]  # raw error stays in server logs

    again = await _post_error(client, {"n8n_execution_id": "1"})
    assert again.json()["result"] == "duplicate_ignored"


async def test_crash_notice_for_unknown_execution_is_ignored(client):
    r = await _post_error(client, {"n8n_execution_id": "does-not-exist"})
    assert r.status_code == 200 and r.json()["result"] == "ignored"


async def test_crash_notice_requires_error_purpose_signature(client, customer_a, workflow):
    await _submit(client, customer_a)
    body = json.dumps({"n8n_execution_id": "1"}).encode()
    headers = {"Content-Type": "application/json", **sign(SECRET, "callback", body)}  # wrong purpose
    r = await client.post(f"{API}/workflows/n8n/error", content=body, headers=headers)
    assert r.status_code == 401
