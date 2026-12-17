"""End-to-end demonstration against the running stack (API + n8n + LLM + Gmail provider).

    python scripts/demo_e2e.py [--api http://localhost:8000] [--mock-google http://localhost:8091]
                               [--skip-failures] [--timeout 600]

Customer A and Customer B each:
  register/login -> connect THEIR OWN Gmail (OAuth) -> submit a different analysis ->
  wait for the shared n8n workflow -> email the report to a separate recipient ->
  verify sender/recipient (API delivery record + provider-side evidence).

Then the failure scenarios: invalid request, cross-customer access, sender override, LLM failure,
research failure, rejected recipient, revoked Gmail authorization.

With the MOCK Google provider the script plays the user's browser on the consent page. With
REAL Google (GOOGLE_OAUTH_AUTHORIZE_URL = accounts.google.com) it prints the consent URL and
waits until you have approved it in your browser. Evidence is written to samples/demo_evidence.json.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = ROOT / "samples" / "requests"
REPORTS = ROOT / "samples" / "reports"
EVIDENCE = ROOT / "samples" / "demo_evidence.json"
PASSWORD = "DemoPassw0rd!"

CUSTOMERS = {
    "A": {"email": "demo.customer.a@example.com", "full_name": "Customer A", "company_name": "Notion team",
          "gmail": "customer.a.sender@gmail.com", "recipient": "manager.a@example.com",
          "request": "customer_a_analysis.json"},
    "B": {"email": "demo.customer.b@example.com", "full_name": "Customer B", "company_name": "Linear team",
          "gmail": "customer.b.sender@gmail.com", "recipient": "manager.b@example.com",
          "request": "customer_b_analysis.json"},
}

PLACEHOLDER_SENDERS = {"customer.a.sender@gmail.com", "customer.b.sender@gmail.com"}

results: list[tuple[str, bool, str]] = []
evidence: dict = {"customers": {}, "failures": {}}


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{' - ' + detail if detail else ''}")
    return ok


class Demo:
    def __init__(self, api: str, mock_google: str, timeout: int) -> None:
        self.api = httpx.Client(base_url=f"{api}/api/v1", timeout=60)
        self.mock_google = mock_google.rstrip("/")
        self.timeout = timeout
        self.tokens: dict[str, dict] = {}
        self.real = False  # set when the API hands out a real accounts.google.com consent URL

    # -------------------------------------------------------------- helpers
    def h(self, key: str) -> dict:
        return self.tokens[key]

    def login(self, key: str) -> None:
        c = CUSTOMERS[key]
        r = self.api.post("/auth/register", json={k: c[k] for k in ("email", "full_name", "company_name")} | {"password": PASSWORD})
        assert r.status_code in (201, 409), r.text
        r = self.api.post("/auth/login", json={"email": c["email"], "password": PASSWORD})
        r.raise_for_status()
        self.tokens[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        check(f"Customer {key} registered and authenticated", True, c["email"])

    def connect_gmail(self, key: str, account: str | None = None) -> dict:
        account = account or CUSTOMERS[key]["gmail"]
        r = self.api.post("/email-connections/gmail/authorize", json={"login_hint": account}, headers=self.h(key))
        r.raise_for_status()
        url = r.json()["authorization_url"]
        if "accounts.google.com" in url:
            self.real = True
            c = CUSTOMERS[key]
            if c["gmail"] in PLACEHOLDER_SENDERS or c["recipient"].endswith("@example.com"):
                raise SystemExit(
                    "REAL Google is configured. Pass your own test accounts, e.g.\n"
                    "  python scripts/demo_e2e.py --skip-failures --sender-a you.a@gmail.com --sender-b you.b@gmail.com "
                    "--recipient-a inbox.a@yourdomain --recipient-b inbox.b@yourdomain\n"
                    "(senders = the Gmail accounts you sign in with; recipients = separate inboxes you control)")
            before = self.api.get("/email-connections", headers=self.h(key)).json()
            previous = before[0].get("connected_at") if before else None
            print(f"\n  >>> Customer {key}: open this URL, sign in as {account} and approve:\n  {url}\n")
            deadline = time.time() + 600
            while time.time() < deadline:
                conns = self.api.get("/email-connections", headers=self.h(key)).json()
                # Wait for a NEW connection; an ACTIVE row left over from an earlier run does not count.
                if conns and conns[0]["status"] == "ACTIVE" and conns[0].get("connected_at") != previous:
                    return conns[0]
                if conns and conns[0].get("last_error_code") and conns[0]["status"] == "ERROR":
                    print(f"  ... connection error: {conns[0]['last_error_code']} (retry the URL)")
                time.sleep(3)
            raise SystemExit("OAuth consent not completed in time")
        # MOCK Google: act as the user's browser on the consent page.
        with httpx.Client(timeout=30) as browser:
            page = browser.get(url.replace("http://localhost:8091", self.mock_google))
            page.raise_for_status()
            fields = {k: html.unescape(v) for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page.text)}
            scopes = re.findall(r'name="scope" value="([^"]+)"', page.text)
            form = list(fields.items()) + [("email", account), ("decision", "allow")] + [("scope", s) for s in scopes]
            consent = browser.post(f"{self.mock_google}/o/oauth2/v2/approve", content=urlencode(form),
                                   headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
            assert consent.status_code == 302, consent.text
            loc = urlsplit(consent.headers["location"])
        callback = self.api.get(f"{loc.path.removeprefix('/api/v1')}?{loc.query}")
        conns = self.api.get("/email-connections", headers=self.h(key)).json()
        return {"callback_status": callback.status_code, **(conns[0] if conns else {})}

    def submit_and_wait(self, key: str, request_file: str) -> dict:
        body = json.loads((REQUESTS / request_file).read_text(encoding="utf-8"))
        r = self.api.post("/analyses", json=body, headers=self.h(key))
        r.raise_for_status()
        analysis = r.json()
        seen = [analysis["status"]]
        deadline = time.time() + self.timeout
        while analysis["status"] not in ("COMPLETED", "FAILED") and time.time() < deadline:
            time.sleep(3)
            analysis = self.api.get(f"/analyses/{analysis['id']}", headers=self.h(key)).json()
            if analysis["status"] != seen[-1]:
                seen.append(analysis["status"])
        analysis["_transitions"] = " -> ".join(seen)
        return analysis

    def outbox(self) -> list[dict]:
        try:
            return httpx.get(f"{self.mock_google}/mock/outbox", timeout=10).json()
        except httpx.HTTPError:
            return []

    # -------------------------------------------------------------- scenarios
    def customer_flow(self, key: str) -> dict:
        c = CUSTOMERS[key]
        print(f"\n== Customer {key} ==")
        self.login(key)
        conn = self.connect_gmail(key)
        check(f"{key}: Gmail connected via OAuth", conn.get("status") == "ACTIVE" and conn.get("sender_email") == c["gmail"],
              f"sender={conn.get('sender_email')} status={conn.get('status')}")

        analysis = self.submit_and_wait(key, c["request"])
        check(f"{key}: analysis completed via shared n8n workflow", analysis["status"] == "COMPLETED", analysis["_transitions"])
        report = self.api.get(f"/analyses/{analysis['id']}/report", headers=self.h(key)).json()
        check(f"{key}: report has source URLs", bool(report.get("sources")) and report["sources"][0]["url"].startswith("http"),
              f"{len(report.get('sources', []))} sources, llm={report.get('llm_provider')}/{report.get('llm_model')}")
        REPORTS.mkdir(parents=True, exist_ok=True)
        stem = f"customer_{key.lower()}_report"
        (REPORTS / f"{stem}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        for fmt, ext in (("markdown", "md"), ("html", "html")):
            text = self.api.get(f"/analyses/{analysis['id']}/report?format={fmt}", headers=self.h(key)).text
            (REPORTS / f"{stem}.{ext}").write_text(text, encoding="utf-8")

        send = self.api.post(f"/analyses/{analysis['id']}/send-email", json={"recipient_email": c["recipient"]}, headers=self.h(key))
        d = send.json() if send.status_code == 201 else send.json().get("error", {}).get("details", {}).get("delivery", {})
        check(f"{key}: email SENT from own Gmail to separate recipient",
              send.status_code == 201 and d["status"] == "SENT" and d["sender_email"] == c["gmail"] and d["recipient_email"] == c["recipient"],
              f"FROM {d.get('sender_email')} TO {d.get('recipient_email')} status={d.get('status')} id={d.get('provider_message_id')}")
        provider_msg = next((m for m in self.outbox() if m["id"] == d.get("provider_message_id")), None)
        if provider_msg is not None:
            check(f"{key}: provider confirms authenticated sender + recipient (MOCK Gmail outbox)",
                  provider_msg["authenticated_sender"] == c["gmail"] and provider_msg["to"] == c["recipient"]
                  and provider_msg["analysis_id"] == analysis["id"],
                  f"authenticated_sender={provider_msg['authenticated_sender']} to={provider_msg['to']}")
        status = self.api.get(f"/analyses/{analysis['id']}", headers=self.h(key)).json()
        check(f"{key}: analysis vs delivery status kept separate",
              status["status"] == "COMPLETED" and status["email_delivery"]["status"] == "SENT")
        evidence["customers"][key] = {
            "customer": c["email"], "analysis_id": analysis["id"], "transitions": analysis["_transitions"],
            "connected_gmail": conn.get("sender_email"), "delivery": d, "provider_message": provider_msg,
            "sources": len(report.get("sources", [])), "llm": f"{report.get('llm_provider')}/{report.get('llm_model')}",
        }
        return analysis

    def failures(self, a_id: str, b_id: str) -> None:
        print("\n== Isolation and failure scenarios ==")
        f = evidence["failures"]

        r = self.api.post("/analyses", json={"company": {"name": "X"}, "competitors": [], "recipient_email": "bad"}, headers=self.h("A"))
        f["invalid_request"] = r.json()["error"]["code"]
        check("Invalid analysis request rejected", r.status_code == 422, f"HTTP {r.status_code} {f['invalid_request']}")

        for label, method, path in (("analysis", "get", f"/analyses/{b_id}"), ("report", "get", f"/analyses/{b_id}/report"),
                                    ("report via send-email", "post", f"/analyses/{b_id}/send-email")):
            r = getattr(self.api, method)(path, headers=self.h("A"))
            check(f"A cannot access B's {label}", r.status_code == 404, f"HTTP {r.status_code}")
        f["cross_customer"] = "404 analysis_not_found"

        before = len(self.outbox())
        r = self.api.post(f"/analyses/{a_id}/send-email", json={"recipient_email": CUSTOMERS["A"]["recipient"],
                                                                 "sender_email": CUSTOMERS["B"]["gmail"]}, headers=self.h("A"))
        check("A cannot choose B's Gmail as sender (request param rejected)", r.status_code == 422 and len(self.outbox()) == before,
              f"HTTP {r.status_code}")

        if self.real:
            # Never send real mail to addresses we do not control, and the revoke simulation only
            # exists in the mock provider: these two scenarios are covered by the mock run and tests.
            print("  (REAL Gmail: skipping rejected-recipient and revoked-authorization simulations)")
        else:
            r = self.api.post(f"/analyses/{a_id}/send-email", json={"recipient_email": "someone@reject.example"}, headers=self.h("A"))
            d = r.json()["error"]["details"]["delivery"] if r.status_code == 502 else {}
            f["rejected_recipient"] = d
            check("Rejected recipient -> delivery FAILED (never SENT)", r.status_code == 502 and d.get("status") == "FAILED",
                  f"{d.get('error', {}).get('code')}")

        if not self.real and self._mock_available():
            httpx.post(f"{self.mock_google}/mock/accounts/{CUSTOMERS['A']['gmail']}/revoke", timeout=10)
            httpx.post(f"{self.mock_google}/mock/accounts/{CUSTOMERS['A']['gmail']}/expire-access-tokens", timeout=10)
            r = self.api.post(f"/analyses/{a_id}/send-email", headers=self.h("A"))
            d = r.json()["error"]["details"]["delivery"] if r.status_code == 502 else {}
            conn = self.api.get("/email-connections", headers=self.h("A")).json()[0]
            f["revoked_authorization"] = {"delivery": d, "connection_status": conn["status"], "last_error_code": conn["last_error_code"]}
            check("Revoked Gmail authorization -> delivery FAILED, connection ERROR",
                  r.status_code == 502 and d.get("status") == "FAILED" and conn["status"] == "ERROR",
                  f"{d.get('error', {}).get('code')}, connection={conn['status']}")
            r = self.api.post(f"/analyses/{a_id}/send-email", headers=self.h("A"))
            check("Send with broken connection refused until reconnect", r.status_code == 409, r.json()["error"]["code"])
            conn = self.connect_gmail("A")
            r = self.api.post(f"/analyses/{a_id}/send-email", headers=self.h("A"))
            check("Reconnect restores sending", r.status_code == 201 and r.json()["sender_email"] == CUSTOMERS["A"]["gmail"])

        for name, file, code in (("LLM failure (n8n)", "failure_llm_simulated.json", "llm_unavailable"),
                                 ("Research failure (n8n)", "failure_research_unreachable.json", "research_failed")):
            a = self.submit_and_wait("A", file)
            f[name] = {"transitions": a["_transitions"], "error": a.get("error")}
            check(f"{name} -> analysis FAILED", a["status"] == "FAILED" and (a.get("error") or {}).get("code") == code,
                  f"{a['_transitions']} {(a.get('error') or {}).get('code')}")

        hist = self.api.get(f"/analyses/{a_id}/email-deliveries", headers=self.h("A")).json()
        f["delivery_history_A"] = [{k: h[k] for k in ("status", "sender_email", "recipient_email", "provider_message_id")} | {"error": (h.get("error") or {}).get("code")} for h in hist]
        check("No FAILED delivery has a provider message id or sent_at",
              all(h["provider_message_id"] is None and h["sent_at"] is None for h in hist if h["status"] == "FAILED"))

    def _mock_available(self) -> bool:
        try:
            return httpx.get(f"{self.mock_google}/health", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--mock-google", default="http://localhost:8091")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--skip-failures", action="store_true")
    ap.add_argument("--sender-a", help="Gmail account Customer A signs in with (required for REAL Google)")
    ap.add_argument("--sender-b", help="Gmail account Customer B signs in with (required for REAL Google)")
    ap.add_argument("--recipient-a", help="Inbox you control that receives Customer A's report")
    ap.add_argument("--recipient-b", help="Inbox you control that receives Customer B's report")
    args = ap.parse_args()
    for key in ("A", "B"):
        for field, value in (("gmail", getattr(args, f"sender_{key.lower()}")), ("recipient", getattr(args, f"recipient_{key.lower()}"))):
            if value:
                CUSTOMERS[key][field] = value.strip().lower()

    demo = Demo(args.api, args.mock_google, args.timeout)
    a = demo.customer_flow("A")
    b = demo.customer_flow("B")
    check("A and B used different sender accounts",
          evidence["customers"]["A"]["delivery"].get("sender_email") != evidence["customers"]["B"]["delivery"].get("sender_email"))
    if not args.skip_failures:
        demo.failures(a["id"], b["id"])

    EVIDENCE.write_text(json.dumps(evidence, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed. Evidence: {EVIDENCE.relative_to(ROOT)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
