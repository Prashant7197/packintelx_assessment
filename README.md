# PackIntel — Competitive Analysis Backend

FastAPI backend + reusable n8n workflow for an AI-powered competitive-analysis proof of concept.
A customer submits their company/product and two competitors. The n8n workflow researches the
public websites (and optionally a search API), and an LLM synthesises an evidence-backed analysis.
The backend validates, grounds, stores and serves the report (JSON, Markdown, HTML), then emails
it **from the customer's own connected Gmail account** to a separate recipient.

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | component diagram, OAuth and analysis→email sequence diagrams |
| [docs/DATABASE.md](docs/DATABASE.md) | ER diagram, tables, constraints that enforce isolation |
| [docs/IMPLEMENTATION_NOTES.md](docs/IMPLEMENTATION_NOTES.md) | design decisions: research, LLM, reuse, isolation, credentials, errors |
| [samples/demo_evidence.json](samples/demo_evidence.json) | output of the end-to-end demo run |

> **What was verified live vs. mocked.** The full stack (FastAPI, PostgreSQL, n8n, public-website
> research) runs for real. Two external services were **simulated by bundled local mocks** because
> no credentials were available while building it:
> **Google OAuth/Gmail** (`tools/mock_google`) and the **Gemini LLM** (`tools/mock_llm`).
> The backend code paths are the same for mock and real providers (only base URLs differ).
> **Live Gmail delivery through Google has not been verified yet.** See
> [Using real Gmail](#using-real-gmail) to run it with your own Google Cloud OAuth client.

---

## Architecture

```
 Client (JWT)                FastAPI backend                         n8n (one reusable workflow)
 ────────────                ───────────────                         ───────────────────────────
 POST /analyses ───────────► AnalysisRequest QUEUED ──► 202
                              │ background task
                              ▼
                             WorkflowExecution PENDING
                             signed POST ───────────────────────────► Webhook
                             (HMAC, timeout, retries)                 Verify signature & payload
                              ◄────────────────────── 202 {execution_id}  (401 if invalid)
                             execution TRIGGERED, analysis RUNNING     │
                                                                      ▼
                                                     ┌─ Build research targets (company, competitor 1, 2)
                                                     ├─ Crawl official website ×3 (robots.txt, rate limit)
                                                     ├─ Web search (Tavily, optional)
                                                     ├─ Collect evidence  S1..Sn  ──(none)──► research_failed
                                                     ├─ Build prompt ─► LLM (Gemini API) ──(error)──► llm_unavailable
                                                     └─ Parse JSON report
                                                                      │
 POST /workflows/n8n/callback ◄────────── signed result (report + evidence) ──┘
   verify HMAC → match (execution, analysis) → idempotency check
   validate CompetitiveReport schema → grounding checks → render Markdown/HTML
   store AnalysisReport (owner = stored analysis.customer_id) → analysis COMPLETED / FAILED

 n8n error workflow ──► POST /workflows/n8n/error (signed)   node crashed → FAILED immediately
 Watchdog (in API)  ──► no result after WORKFLOW_TIMEOUT_SECONDS → FAILED (workflow_timeout)
```

### Status tracking: callback, not polling

The backend uses **callbacks**. n8n answers the trigger immediately (202 with its execution id)
and posts the result to the backend when it finishes. This avoids holding connections open for
minutes, needs no n8n API key, and works with n8n Cloud and self-hosted alike. Two safety nets
cover lost callbacks:

* the **n8n error workflow** reports crashes immediately, matched by n8n execution id;
* the backend **watchdog** marks runs FAILED (`workflow_timeout`) if nothing arrives within
  `WORKFLOW_TIMEOUT_SECONDS` (default 15 min), and never-dispatched analyses as `dispatch_timeout`.

| Analysis status | Set when |
|---|---|
| `QUEUED` | Request validated and stored (response to `POST /analyses`) |
| `RUNNING` | n8n accepted the signed trigger |
| `COMPLETED` | Valid report received, grounded and stored |
| `FAILED` | Trigger rejected/unreachable, research or LLM failure, invalid report, crash, timeout |

Email delivery status is separate (`email_delivery.status`, `NOT_REQUESTED` until Phase 3).

### Webhook security (both directions)

| | backend → n8n (trigger) | n8n → backend (result / error) |
|---|---|---|
| Auth | HMAC-SHA256, purpose `trigger` | HMAC-SHA256, purpose `callback` / `error` |
| Signed message | `trigger.v1.<ts>.<sha256(body)>` | `callback.v1.<ts>.<sha256(body)>` |
| Headers | `X-PackIntel-Timestamp`, `X-PackIntel-Signature: v1=<hex>` | same |
| Replay window | 5 min | 5 min (`CALLBACK_SIGNATURE_TOLERANCE_SECONDS`) |
| Verified by | first Code node in the workflow | `/workflows/n8n/*` before parsing the body |

* Different purpose prefixes stop a signature for one direction being replayed in the other.
* The callback URL comes from n8n's environment (`PACKINTEL_CALLBACK_URL`), never from the request.
* The trigger payload has **no customer id, no recipient email and no secrets**: just the analysis
  id, execution id and analysis input.
* The callback is matched on **(execution_id, analysis_id)**, and the report owner is copied from
  the stored analysis. Callback data can never re-assign a report to another customer.
* **Duplicate protection:** row locks (`SELECT … FOR UPDATE`) plus terminal-state checks. Repeat or
  late callbacks get `duplicate_ignored` and are counted on the execution. A unique constraint on
  `analysis_reports.analysis_id` backs this up.

### Timeouts and retries

| Step | Policy |
|---|---|
| Backend → n8n webhook | connect 5 s / read 15 s; up to 3 attempts with exponential backoff on connection errors and HTTP 429/502/503/504. Read timeouts are **not** retried (n8n may already be running, so a resend could start a duplicate run); the run is treated as started and the watchdog covers it. Other 4xx fail immediately (`workflow_rejected`). |
| Crawler | 15 s per request, ≥ 1 s between requests (or robots `Crawl-delay`), 90 s budget per company, max 6 pages. |
| Tavily | 20 s, 2 tries; failure is recorded and research continues. |
| LLM | 240 s, 3 tries, 5 s apart; then the error branch reports `llm_unavailable`. |
| n8n → backend callback | 30 s, 4 tries, 3 s apart (idempotent on the backend). |
| Whole workflow | n8n `executionTimeout` 900 s; backend watchdog 900 s. |

---

## Customer-specific Gmail (OAuth 2.0)

Each customer connects **their own** Gmail account. Reports are sent through the Gmail API with
that customer's OAuth token, so the email really comes from their mailbox. There is no shared
sender account.

| Step | Endpoint | Notes |
|---|---|---|
| 1 | `POST /api/v1/email-connections/gmail/authorize` (JWT) | creates a single-use, 10-minute, customer-bound OAuth state + PKCE; returns Google's consent URL |
| 2 | browser → Google consent → `GET /api/v1/email-connections/gmail/callback?code&state` | state validated and consumed; code exchanged; `gmail.send` scope required; sender = Google-verified email from userinfo |
| 3 | `GET /api/v1/email-connections` (JWT) | metadata only: sender, status, scopes, timestamps (never tokens) |
| 4 | `POST /api/v1/analyses/{id}/send-email` (JWT) `{"recipient_email": "..."}` | sender = caller's connection; 201 `SENT` with Gmail message id, or 502 `FAILED` |
| 5 | `GET /api/v1/analyses/{id}/email-deliveries` (JWT) | delivery history |
| 6 | `DELETE /api/v1/email-connections/gmail` (JWT) | revokes at Google, deletes stored tokens |

**Security properties**

* **Sender selection:** `email_connections WHERE customer_id = <JWT customer>`. Request bodies are
  strict, so `sender_email`, `from`, `email_connection_id` or `customer_id` gets a 422.
* **Verified sender:** `sender_email` comes from Google's userinfo for the authorized account, not
  from `login_hint` or any user input. Gmail's `users/me` is bound to the token, so Google itself
  enforces it.
* **No shared mailboxes:** an address can be ACTIVE for only one customer (partial unique index).
  A second customer trying to connect it gets `gmail_account_in_use`, and the first customer's
  grant is not revoked.
* **CSRF / state:**
  * 256-bit random state, stored only as a SHA-256 hash;
  * bound to the initiating customer, expires after 10 minutes, consumed on first use;
  * PKCE S256, with the verifier stored encrypted;
  * the redirect URI is fixed server-side (no open redirect).
* **Tokens:** Fernet-encrypted at rest (key-rotation capable). Decrypted only in memory for a
  refresh or send; never in responses, logs, URLs or n8n payloads.
* **Refresh:** transparent when the access token is within 60 s of expiry. On a Gmail 401 there is
  one forced refresh and one retry. `invalid_grant` (revoked or expired) sets the connection to
  `ERROR` and wipes the dead grant; sending is refused (`email_connection_invalid`) until the
  customer reconnects.
* **Delivery truth:** `SENT` only when Gmail returns a message id. Timeouts are recorded as
  `FAILED` with `gmail_timeout` (outcome unknown). Stuck `PENDING`/`SENDING` rows are failed by the
  watchdog, never assumed sent.

**Why the backend sends, not n8n:** sending from n8n would put customer tokens into workflow
inputs and n8n's execution history. n8n stays credential-free; only the backend holds tokens.

### Using real Gmail

1. In Google Cloud Console: create a project, **enable the Gmail API**, configure the OAuth consent
   screen (External, *Testing*), and **add both test Gmail accounts as test users**.
2. Create an OAuth client of type *Web application* with the authorized redirect URI
   `http://localhost:8000/api/v1/email-connections/gmail/callback`.
3. In `.env`: set `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET`, and **delete** the
   `GOOGLE_OAUTH_*_URL`, `GOOGLE_USERINFO_URL` and `GMAIL_API_BASE_URL` overrides (the defaults are
   Google's real endpoints). Then `docker compose up -d --force-recreate api`.
4. Run `python scripts/demo_e2e.py --skip-failures`. For each customer it prints the Google consent
   URL; sign in with that customer's Gmail account. Recipients should be inboxes you control.

Testing-mode limits: only listed test users can connect; `gmail.send` is a sensitive scope, so
Google shows an "unverified app" warning and **refresh tokens expire after 7 days** (the
connection then turns `ERROR` and asks for a reconnect).

### Mock Google (default in this repo)

[`tools/mock_google`](tools/mock_google/server.py) implements the same endpoints: the consent
page, token (authorization code + PKCE, refresh), revoke, userinfo and `messages.send`. It runs
at `localhost:8091` (browser) and `mock-google:8080` (API). Mock-only admin endpoints provide
evidence and simulate failures: `GET /mock/outbox` (the authenticated sender of every message),
`POST /mock/accounts/{email}/revoke`, `/expire-access-tokens`, `/mock/fail-next`, and recipients on
`*reject*` domains are refused.

---

## The n8n workflow

Exported JSON: [`n8n/workflows/competitive_analysis.json`](n8n/workflows/competitive_analysis.json)
(main workflow, 19 nodes, plus an error-handler workflow with 3 nodes).
The Code-node sources are kept as readable files in [`n8n/code/`](n8n/code/) and assembled by
[`n8n/build_workflow.py`](n8n/build_workflow.py). Edit the `.js` files, then regenerate.

| # | Node | What it does |
|---|---|---|
| 1 | Analysis Request Webhook | `POST /webhook/competitive-analysis`, responds via Respond nodes |
| 2 | Verify Signature & Payload | HMAC + replay check, payload shape (2 competitors, UUIDs) |
| 3 | Request Valid? → Respond 202 / 401 | Acknowledges with n8n's execution id, or rejects |
| 4 | Build Research Targets | One item per party: company, competitor 1, competitor 2 |
| 5 | Crawl Official Website | robots.txt, landing page, link discovery (pricing, features, product, customers, solutions, about, blog), text and price extraction |
| 6 | Search API Enabled? → Web Search (Tavily) → Attach Search Results | Optional third-party results when `TAVILY_API_KEY` is set |
| 7 | Collect Evidence | Numbered evidence `S1..Sn`: URL, company, category, extracted text, detected prices, timestamp |
| 8 | Evidence Collected? | No evidence at all → `research_failed` |
| 9 | Build LLM Request → LLM Analysis (Gemini) | Strict grounding prompt, JSON output mode, temperature 0.2 |
| 10 | Parse LLM Report / Build LLM Failure | Valid JSON → completed; HTTP failure, blocked or truncated output → failed |
| 11 | Sign Callback → Send Result to Backend | Serialise once, sign exact bytes, POST with retries |

**The same workflow serves every customer.** Nothing customer-specific is hard-coded; each run is
driven entirely by the webhook payload.

### Research sources and access policy

* **Official websites:** the URLs the customer supplied, plus same-site pages discovered from the
  landing page's links (pricing, features, product, customers, solutions, about, blog).
* **Search (optional):** Tavily Search API, 5 results per company, recorded as `web_search` evidence.
* **Access policy:** robots.txt is fetched first and honoured (Allow/Disallow, longest match,
  wildcards, Crawl-delay). The bot identifies itself as `PackIntelResearchBot/1.0`. There are no
  cookies, logins or JS execution. 401/402/403 pages and login/checkout paths are recorded as
  *access restricted* and never retried or worked around. HTTP 429 increases the delay.
* **Limitations:** pages rendered only client-side produce little text. Pricing behind "contact
  sales" or regional selectors may be missing; it is then reported as *unavailable* rather than
  guessed. No paid data sources are used.

### LLM approach

* Gemini `generateContent` via the HTTP Request node (`GEMINI_API_BASE_URL`, `GEMINI_MODEL`,
  key in the `x-goog-api-key` header from n8n's environment).
* The system prompt forbids inventing prices, features or statistics, requires evidence ids on every
  fact, tells the model to mark gaps as unavailable, and treats page text as untrusted (a
  prompt-injection guard).
* JSON output mode with a schema skeleton in the prompt; the backend validates it with Pydantic.
* **Facts vs interpretation:** `SourcedFact` items need ≥ 1 evidence id. `Interpretation` items
  (summary, strengths/weaknesses, gaps, SWOT, recommendations) are labelled *(AI interpretation)*
  in every rendered report.

**Server-side grounding** ([`app/services/report_quality.py`](app/services/report_quality.py)) is
applied before anything is stored:
1. citations to evidence that was never collected are removed;
2. facts left without a citation are dropped;
3. a numeric price must appear in its cited evidence text, otherwise the plan is dropped (this
   catches invented prices);
4. "verified" comparison cells without a source are downgraded to *unavailable*;
5. company and competitor names and websites are overwritten from the stored request.

What was removed is recorded in `report_metadata.quality`.

### Mock LLM (no API key yet)

Until a Gemini key is configured, `GEMINI_API_BASE_URL` points at the bundled
[`tools/mock_llm`](tools/mock_llm/server.py) service. It implements the same `generateContent` API
and builds a schema-valid report **only from the collected evidence**. Profile facts are real
excerpts with citations, and prices are copied from the pricing pages. Its analysis sections are
labelled `[MOCK LLM]` placeholders. Including `SimulateLLMFailure` in a company name makes it
return HTTP 503, which exercises the LLM-failure path end-to-end.

**Switching to real Gemini:** in `.env`, set `GEMINI_API_KEY=<key from aistudio.google.com>` and
`GEMINI_API_BASE_URL=https://generativelanguage.googleapis.com`, then
`docker compose up -d --force-recreate n8n-import n8n`.

---

## Report schema

Defined in [`app/schemas/report.py`](app/schemas/report.py) (`CompetitiveReport`, schema 1.0):

| Section | Type |
|---|---|
| `executive_summary` | summary + key findings (interpretations) |
| `company_profile`, `competitor_profiles[2]` | overview, products/services, key features, target customers, positioning, differentiators, go-to-market (all `SourcedFact`), `pricing` {status available/partial/unavailable, model, plans[] with sources}, `unavailable_information[]` |
| `comparison_table`, `feature_comparison`, `pricing_comparison`, `positioning_comparison` | rows of {dimension, company, competitor_1, competitor_2} cells with value, `verified`/`unavailable` status, and sources |
| `similarities`, `differences` | interpretations |
| `strengths_weaknesses[]` | per party: strengths and weaknesses |
| `swot` | strengths, weaknesses, opportunities, threats |
| `market_gaps`, `underserved_needs`, `opportunities`, `threats` | interpretations |
| `recommendations[]` | priority, title, description, rationale, impact, effort, timeframe, sources (sorted by priority) |
| `action_items[]` | prioritised actions with owner and timeframe |
| `limitations[]` | stated limitations |

Evidence (`sources`) is stored alongside: `id, company_role, company_name, category, source_type,
url, title, extracted_text, detected_prices, retrieved_at`. The rendered Markdown and HTML contain
16 sections, ending with *Sources & references*.

Samples: [`samples/reports/`](samples/reports/) (JSON + Markdown + HTML for Customer A and B,
produced by a live run with the mock LLM).

---

## Project structure

```
app/
├── api/v1/routes/          auth.py, analyses.py, workflows.py (n8n callbacks), health.py
├── controllers/            HTTP use-case orchestration + response mapping
├── services/
│   ├── analysis_service.py     customer-scoped analysis use cases
│   ├── workflow_service.py     dispatch, callback handling, crash notices, watchdog
│   ├── report_quality.py       grounding checks
│   ├── report_renderer.py      Markdown + HTML from one document model
│   ├── email_connection_service.py  Gmail OAuth flow, encrypted tokens, refresh, revoke
│   ├── email_delivery_service.py    send report FROM own Gmail, PENDING→SENDING→SENT/FAILED
│   ├── email_composer.py       subject/body/attachments for the report email
│   ├── jobs.py                 background dispatch job, watchdog loop
│   └── status.py               analysis state machine
├── integrations/workflow/  base.py (protocol), n8n.py (webhook client), signing.py (HMAC), factory.py
├── integrations/email/     EmailSender protocol, gmail.py (Gmail API sender)
├── integrations/google/    oauth.py (Authorization Code + PKCE, refresh, revoke, userinfo)
├── repositories/ models/ schemas/ (report.py, workflow.py, …) auth/ core/ db/ utils/
n8n/
├── code/*.js               Code-node sources (readable, tested)
├── build_workflow.py       generates the importable workflow JSON
├── workflows/competitive_analysis.json   exported workflows (main + error handler)
└── tests/harness.js        runs Code-node files outside n8n for contract tests
tools/mock_llm/             Gemini-compatible mock for keyless testing
tools/mock_google/          Google OAuth + Gmail API mock (consent page, tokens, outbox)
docs/                       architecture, database and implementation notes
samples/requests/           sample analysis requests (A, B, two failure cases)
samples/reports/            generated sample reports
postman/                    Postman collection
scripts/demo_e2e.py         live end-to-end demo (A, B, failures, isolation)
alembic/versions/           initial schema; workflow callbacks + report metadata; OAuth states + delivery tracking
tests/                      unit, API, n8n JS contract, migration-drift tests
```

## Database schema

```
customers 1──* email_connections
customers 1──* analysis_requests 1──1 analysis_reports
                                 1──* workflow_executions
                                 1──* email_deliveries *──1 email_connections
```

| Table | Key columns |
|---|---|
| `customers` | email (unique), hashed_password (Argon2id), full_name, company_name, is_active |
| `analysis_requests` | customer_id, company name/website/description, competitor_{1,2}_{name,website}, priorities, recipient_email, status, error_code/message, started_at, completed_at |
| `workflow_executions` | analysis_id, customer_id, workflow_name, external_execution_id (n8n), attempt, status (PENDING/TRIGGERED/RUNNING/SUCCEEDED/FAILED), triggered_at, finished_at, callback_received_at, duplicate_callbacks, error_code/message |
| `analysis_reports` | analysis_id (unique), customer_id, structured_data (JSONB), markdown_content, html_content, sources (JSONB), llm_provider, llm_model, schema_version, report_metadata (JSONB) |
| `oauth_states` | customer_id, state_hash (sha256), code_verifier_encrypted, expires_at, consumed_at |
| `email_connections` | customer_id, provider, sender_email (Google-verified), status, encrypted_credentials, scopes, token_expires_at, provider_account_id, connected/revoked/last_used_at, last_error_code |
| `email_deliveries` | analysis_id, customer_id, email_connection_id, sender_email, recipient_email, subject, status, provider_message_id, error_code/message, sending_started_at, sent_at, failed_at |

All tables have UUID primary keys and `created_at`/`updated_at`. Every child table carries
`customer_id` for single-predicate ownership checks. Status columns are VARCHAR + CHECK constraints.

---

## API

Docs: **http://localhost:8000/docs**

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/v1/auth/register` · `/auth/login` | – | Register / get JWT |
| GET | `/api/v1/auth/me` | JWT | Current customer |
| POST | `/api/v1/analyses` | JWT | Submit → 202 `QUEUED`, workflow triggered in background |
| GET | `/api/v1/analyses` | JWT | List own analyses (`status`, `limit`, `offset`) |
| GET | `/api/v1/analyses/{id}` | JWT | Status, error, email-delivery status, report availability |
| GET | `/api/v1/analyses/{id}/report` | JWT | `?format=json` (default) / `markdown` / `html`; 409 if not ready or failed |
| POST | `/api/v1/email-connections/gmail/authorize` | JWT | Start Gmail OAuth (consent URL) |
| GET | `/api/v1/email-connections/gmail/callback` | OAuth state | Google redirect target (browser) |
| GET | `/api/v1/email-connections` | JWT | Own connections (metadata only) |
| DELETE | `/api/v1/email-connections/gmail` | JWT | Disconnect + revoke at Google |
| POST | `/api/v1/analyses/{id}/send-email` | JWT | Email report FROM own Gmail TO recipient (201 SENT / 502 FAILED) |
| GET | `/api/v1/analyses/{id}/email-deliveries` | JWT | Delivery history |
| POST | `/api/v1/workflows/n8n/callback` | HMAC | n8n result callback (machine-to-machine) |
| POST | `/api/v1/workflows/n8n/error` | HMAC | n8n error-workflow notice (machine-to-machine) |
| GET | `/api/v1/health/live` · `/health/ready` | – | Probes |

Errors always use `{"error": {"code", "message", "details", "request_id"}}`. Failure codes seen on
analyses: `workflow_unavailable`, `workflow_rejected`, `workflow_dispatch_error`, `research_failed`,
`llm_unavailable`, `llm_invalid_output`, `llm_incomplete_output`, `report_validation_failed`,
`workflow_error`, `workflow_timeout`, `dispatch_timeout`. Delivery/connection codes:
`email_not_connected`, `email_connection_invalid`, `recipient_equals_sender`, `delivery_in_progress`,
`gmail_auth_revoked`, `gmail_rejected`, `gmail_unavailable`, `gmail_timeout`, `gmail_rate_limited`,
`delivery_outcome_unknown`, and OAuth callback codes `oauth_invalid_state`, `oauth_access_denied`,
`gmail_scope_missing`, `gmail_account_in_use`.

**Postman:** import [`postman/PackIntel.postman_collection.json`](postman/PackIntel.postman_collection.json)
and run the folders in order (auth → A & B analyses → reports → isolation → failures).

---

## Running

### 1. Configure

```bash
cp .env.example .env     # then fill in the secrets (generation commands are in the file)
```

| Variable | Used by | Description |
|---|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` / `POSTGRES_HOST_PORT` | db | Postgres container |
| `DATABASE_URL` | api, alembic | `postgresql+asyncpg://…` (compose overrides it for the api container) |
| `JWT_SECRET_KEY` | api | ≥ 32 chars |
| `JWT_ALGORITHM`, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | api | defaults HS256 / 60 |
| `CREDENTIALS_ENCRYPTION_KEY` | api | Fernet key(s) for OAuth tokens at rest (comma-separated = rotation) |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` | api | Google OAuth client |
| `GOOGLE_OAUTH_AUTHORIZE_URL`, `GOOGLE_OAUTH_TOKEN_URL`, `GOOGLE_OAUTH_REVOKE_URL`, `GOOGLE_USERINFO_URL`, `GMAIL_API_BASE_URL` | api | provider endpoints (defaults = real Google; `.env` points them at the mock) |
| `OAUTH_STATE_TTL_SECONDS`, `EMAIL_SENDING_TIMEOUT_SECONDS` | api | state lifetime (600), stuck-delivery timeout (600) |
| `WORKFLOW_BACKEND` | api | `n8n` (or `deferred` = no workflow) |
| `N8N_WEBHOOK_URL` | api | webhook URL (compose sets `http://n8n:5678/webhook/competitive-analysis`) |
| `PACKINTEL_WORKFLOW_SECRET` | api + n8n | shared HMAC secret, ≥ 32 chars |
| `PACKINTEL_CALLBACK_URL` | n8n | backend callback URL (`http://api:8000/api/v1/workflows/n8n/callback`) |
| `N8N_ENCRYPTION_KEY` | n8n | n8n's own credential-encryption key |
| `GEMINI_API_KEY`, `GEMINI_API_BASE_URL`, `GEMINI_MODEL` | n8n | LLM (mock by default, see above) |
| `TAVILY_API_KEY` | n8n | optional web search; empty = skipped |
| `RESEARCH_MAX_PAGES_PER_COMPANY`, `RESEARCH_REQUEST_DELAY_MS` | n8n | crawler limits (6 pages, 1000 ms) |
| `WORKFLOW_TIMEOUT_SECONDS`, `WATCHDOG_ENABLED`, `WATCHDOG_INTERVAL_SECONDS` | api | stale-run watchdog |
| `N8N_CONNECT_TIMEOUT_SECONDS`, `N8N_READ_TIMEOUT_SECONDS`, `N8N_MAX_ATTEMPTS`, `N8N_RETRY_BACKOFF_SECONDS` | api | trigger timeouts/retries |
| `CALLBACK_SIGNATURE_TOLERANCE_SECONDS`, `CALLBACK_MAX_BODY_BYTES` | api | callback verification |

### 2. Start everything

```bash
docker compose up -d --build
# If your Docker asks for extra "bake" privileges, build the images directly instead:
#   docker build -t packintel-api . && docker build -t packintel-mock-llm tools/mock_llm
#   docker compose up -d
```

Compose starts `db`, `api` (runs `alembic upgrade head`), `mock-llm`, `mock-google`, and `n8n-import`. That
one-shot service imports [`competitive_analysis.json`](n8n/workflows/competitive_analysis.json)
and publishes the workflow before `n8n` starts, so **no manual n8n setup is needed**. The n8n editor
is at http://localhost:5678 (create an owner account on first visit to inspect executions).

After editing `n8n/code/*.js`: `python n8n/build_workflow.py && docker compose up -d --force-recreate n8n-import n8n`.

**n8n Cloud / existing n8n instead:** import the JSON (*Workflows → Import from file*), set the
environment variables listed under `x-n8n-env` in `docker-compose.yml` (self-hosted), publish the
main workflow, and point `N8N_WEBHOOK_URL` at its production webhook URL. Note that n8n Cloud does
not allow `$env` access in Code nodes; there the secrets would move into n8n credentials.

### 3. Demo

```bash
python scripts/demo_e2e.py
# Customer A and B: register, connect own Gmail (OAuth), analyse via the shared n8n workflow,
# send the report FROM own Gmail TO a separate recipient and verify it. Then: invalid request,
# cross-customer access, sender override, rejected recipient, revoked authorization + reconnect,
# LLM failure, research failure. Evidence goes to samples/demo_evidence.json.
```

### Tests

```bash
pytest                                                     # SQLite; JS contract tests need Node.js
TEST_DATABASE_URL=postgresql+asyncpg://packintel:<pw>@localhost:5434/packintel_test pytest   # + migration drift
```

---

## Security notes

* Secrets live only in `.env` (git- and docker-ignored). The workflow JSON reads them from n8n's
  environment at runtime, so the export contains none. n8n only receives the variables it needs.
* Customer identity comes only from the JWT. Workflow callbacks resolve ownership from stored rows.
* All workflow traffic is HMAC-signed, bound to its direction, replay-limited and idempotent.
* User-supplied websites are SSRF-checked (no private, loopback or internal hosts) before n8n
  fetches them.
* The HTML report escapes all third-party text and is served with `Content-Security-Policy: default-src 'none'`.
* Raw n8n or LLM error details stay in server logs. Customers see stable error codes and safe messages.

## Known limitations

* **Gmail:** no Google Cloud OAuth client or test Gmail accounts were available while building, so
  OAuth and sending were verified against the bundled mock Google provider (same protocol,
  same backend code). **Live Gmail delivery has not been verified.** Follow
  [Using real Gmail](#using-real-gmail). Google's testing mode limits connections to listed test
  users, and refresh tokens expire after 7 days.
* **OAuth callback:** it is a browser redirect without a JWT. State-to-customer binding stops forged
  and replayed callbacks, but there is no extra browser-session cookie binding (the PoC has no
  frontend session).
* **LLM:** no Gemini key was available while building, so the live runs used the mock LLM. The
  real-Gemini path uses the same HTTP node and response parsing, but has not been run against the
  live API yet.
* **Tavily:** search is wired and conditional on `TAVILY_API_KEY`, but has not been run live
  (no key configured).
* **Crawler:** the regex-based HTML extraction is basic. JS-only pages yield little text; there is no
  headless browser, by design (no bypassing of site behaviour).
* **Watchdog:** runs in the API process (single instance). A multi-instance deployment would move
  it to a scheduler or job queue; row locks with `SKIP LOCKED` already make concurrent sweeps safe.
* **Auth:** no refresh tokens or login rate limiting (out of scope for the PoC).
