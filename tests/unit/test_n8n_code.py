"""Contract tests for the n8n Code-node JavaScript (requires Node.js; skipped otherwise).

These guarantee that the Python backend and the n8n workflow agree on HMAC signing, and that
the crawler honours robots.txt / access restrictions, without needing a running n8n.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from app.integrations.workflow.signing import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    canonical_json,
    sign,
    verify_signature,
)
from app.schemas.report import EvidenceItem

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "n8n" / "code"
HARNESS = ROOT / "n8n" / "tests" / "harness.js"
NODE = shutil.which("node")
SECRET = "n8n-contract-test-secret-0123456789abcdef"
ENV = {"PACKINTEL_WORKFLOW_SECRET": SECRET, "PACKINTEL_CALLBACK_URL": "http://api:8000/api/v1/workflows/n8n/callback"}

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js not installed")


def run(code_file: str, context: dict, tmp_path: Path) -> dict:
    ctx = tmp_path / f"ctx-{uuid.uuid4().hex}.json"
    ctx.write_text(json.dumps(context), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(HARNESS), str(CODE / code_file), str(ctx)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_all_code_nodes_compile():
    files = sorted(str(p) for p in CODE.glob("*.js"))
    proc = subprocess.run([NODE, str(HARNESS), "--compile", *files], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def _trigger_payload(name: str = "Café Ünïcode GmbH") -> dict:
    return {
        "analysis_id": str(uuid.uuid4()),
        "execution_id": str(uuid.uuid4()),
        "attempt": 1,
        "company": {"name": name, "website": "https://example.com/", "description": 'He said "hi" & left\n'},
        "competitors": [
            {"name": "Rival – One", "website": "https://rival1.example/"},
            {"name": "Rival Two", "website": "https://rival2.example/path?x=1&y=2"},
        ],
        "priorities": ["pricing"],
    }


def _webhook_item(payload: dict, headers: dict[str, str], body: bytes | None = None) -> dict:
    # n8n parses the JSON body and lower-cases header names.
    return {"json": {"headers": {k.lower(): v for k, v in headers.items()},
                     "body": json.loads(body if body is not None else canonical_json(payload))}}


def test_backend_signed_trigger_is_accepted_by_n8n(tmp_path):
    payload = _trigger_payload()
    body = canonical_json(payload)
    out = run("verify_request.js", {"input": [_webhook_item(payload, sign(SECRET, "trigger", body))], "env": ENV}, tmp_path)
    result = out["result"][0]["json"]
    assert result["valid"] is True, result
    assert result["request"]["company"]["name"] == "Café Ünïcode GmbH"


@pytest.mark.parametrize("attack", ["tampered", "wrong_secret", "stale", "callback_purpose", "unsigned"])
def test_n8n_rejects_bad_triggers(tmp_path, attack):
    payload = _trigger_payload()
    body = canonical_json(payload)
    headers = sign(SECRET, "trigger", body)
    if attack == "tampered":
        payload["company"]["name"] = "Evil"
    elif attack == "wrong_secret":
        headers = sign("x" * 40, "trigger", body)
    elif attack == "stale":
        headers = sign(SECRET, "trigger", body, now=int(time.time()) - 3600)
    elif attack == "callback_purpose":
        headers = sign(SECRET, "callback", body)
    elif attack == "unsigned":
        headers = {}
    out = run("verify_request.js", {"input": [_webhook_item(payload, headers, canonical_json(payload))], "env": ENV}, tmp_path)
    assert out["result"][0]["json"]["valid"] is False


@pytest.mark.parametrize(("code_file", "purpose"), [("sign_callback.js", "callback"), ("build_error_notice.js", "error")])
def test_n8n_signatures_verify_in_backend(tmp_path, code_file, purpose):
    if purpose == "callback":
        item = {"analysis_id": str(uuid.uuid4()), "execution_id": str(uuid.uuid4()), "status": "completed",
                "report": {"note": "Ünïcode – “quotes” 🚀"}, "evidence": []}
    else:
        item = {"execution": {"id": "321", "lastNodeExecuted": "Crawl Official Website",
                              "error": {"message": "boom"}}, "workflow": {"id": "w"}}
    out = run(code_file, {"input": [{"json": item}], "env": ENV}, tmp_path)["result"][0]["json"]
    body = out["body"].encode("utf-8")
    verify_signature(SECRET, purpose, body, out["timestamp"], out["signature"], tolerance_seconds=60)
    if purpose == "callback":
        assert json.loads(body) == item
        assert out["url"] == ENV["PACKINTEL_CALLBACK_URL"]
    else:
        assert json.loads(body)["n8n_execution_id"] == "321"
        assert out["url"].endswith("/api/v1/workflows/n8n/error")


# ------------------------------------------------------------------------------ crawler


def _html(title: str, body: str, links: str = "") -> str:
    return f"<html><head><title>{title}</title></head><body><nav>{links}</nav><main>{body}</main></body></html>"


FILLER = "This sentence exists to make the page long enough to count as readable content. " * 3

SITE = {
    "https://acme.example/robots.txt": {
        "headers": {"content-type": "text/plain"},
        "body": "User-agent: *\nDisallow: /internal\nAllow: /internal/public\n\nUser-agent: OtherBot\nDisallow: /",
    },
    "https://acme.example/": {
        "body": _html(
            "Acme – Widgets for teams",
            f"<h1>Acme builds widgets for modern finance teams.</h1><p>{FILLER}</p>",
            '<a href="/pricing">Pricing</a> <a href="/features">Features</a> '
            '<a href="/internal/product-tour">Product tour</a> <a href="/login">Log in</a> '
            '<a href="/customers">Customers</a> <a href="https://other.example/x">External</a>',
        )
    },
    "https://acme.example/pricing": {
        "body": _html("Pricing", f"<p>Starter $12 per user/month. Business 49 USD per month.</p><p>{FILLER}</p>")
    },
    "https://acme.example/features": {"body": _html("Features", f"<p>Real-time sync and audit logs.</p><p>{FILLER}</p>")},
    "https://acme.example/customers": {"status": 403, "body": "Forbidden"},
    "https://acme.example/about": {"status": 404, "body": "Not found"},
}


def test_crawler_honours_robots_and_access_restrictions(tmp_path):
    target = {"analysis_id": "a", "execution_id": "e", "role": "competitor_1", "name": "Acme",
              "website": "https://acme.example/", "description": None}
    out = run("crawl_website.js", {"input": [{"json": target}], "env": {"RESEARCH_MAX_PAGES_PER_COMPANY": "6", "RESEARCH_REQUEST_DELAY_MS": "0"}, "site": SITE}, tmp_path)
    research = out["result"]["json"]["research"]
    requested = out["requested"]

    assert requested[0] == "https://acme.example/robots.txt"  # robots first
    assert research["robots"] == "honoured"
    assert "https://acme.example/internal/product-tour" not in requested  # disallowed: never fetched
    assert "https://acme.example/login" not in requested  # login pages are never accessed
    assert not any("other.example" in u for u in requested)  # same-site only

    reasons = {s["url"]: s["reason"] for s in research["skipped"]}
    assert reasons["https://acme.example/internal/product-tour"] == "disallowed by robots.txt"
    assert "access restricted (HTTP 403)" in reasons["https://acme.example/customers"]

    pages = {p["category"]: p for p in research["pages"]}
    assert set(pages) == {"homepage", "pricing", "features"}
    assert pages["homepage"]["title"] == "Acme – Widgets for teams"
    assert "$12 per user/month" in pages["pricing"]["prices"]
    assert "49 USD per month" in pages["pricing"]["prices"]
    assert "<" not in pages["features"]["text"]


def test_crawler_survives_unreachable_site(tmp_path):
    target = {"role": "company", "name": "Ghost", "website": "https://ghost.invalid/"}
    out = run("crawl_website.js", {"input": [{"json": target}], "env": {}, "site": {}, "env": {"RESEARCH_REQUEST_DELAY_MS": "0"}}, tmp_path)
    research = out["result"]["json"]["research"]
    assert research["pages"] == [] and research["robots"] == "unreachable"
    assert research["errors"]


def test_collect_evidence_produces_valid_citable_items(tmp_path):
    request = _trigger_payload("Acme")
    crawled = run(
        "crawl_website.js",
        {"input": [{"json": {"role": "company", "name": "Acme", "website": "https://acme.example/"}}], "site": SITE, "env": {"RESEARCH_REQUEST_DELAY_MS": "0"}},
        tmp_path,
    )["result"]["json"]
    parties = [crawled,
               {"role": "competitor_1", "name": "R1", "website": "https://r1.invalid", "research": {"pages": []}},
               {"role": "competitor_2", "name": "R2", "website": "https://r2.invalid", "research": {"pages": []}}]
    out = run(
        "collect_evidence.js",
        {"input": [{"json": p} for p in parties],
         "nodes": {"Verify Signature & Payload": [{"json": {"request": request}}]}},
        tmp_path,
    )["result"][0]["json"]
    assert out["sufficient"] is True
    assert [e["id"] for e in out["evidence"]] == ["S1", "S2", "S3"]
    for e in out["evidence"]:
        EvidenceItem.model_validate(e)  # matches the backend's evidence schema
    assert out["research_summary"]["parties_without_evidence"] == ["R1", "R2"]


def test_no_evidence_routes_to_research_failure(tmp_path):
    request = _trigger_payload("Ghost")
    parties = [{"role": r, "name": r, "research": {"pages": []}} for r in ("company", "competitor_1", "competitor_2")]
    out = run("collect_evidence.js", {"input": [{"json": p} for p in parties],
                                      "nodes": {"Verify Signature & Payload": [{"json": {"request": request}}]}},
              tmp_path)["result"][0]["json"]
    assert out["sufficient"] is False
    failure = run("build_research_failure.js", {"input": [{"json": out}]}, tmp_path)["result"][0]["json"]
    assert failure["status"] == "failed" and failure["error"]["code"] == "research_failed"
    assert failure["analysis_id"] == request["analysis_id"]


def test_signature_headers_are_header_safe():
    h = sign(SECRET, "trigger", b"{}")
    assert set(h) == {TIMESTAMP_HEADER, SIGNATURE_HEADER}
