# Implementation notes

A short guide to the design decisions, intended for the technical walkthrough.

## 1. Architecture

* **FastAPI backend** in layers: routes → controllers → services → repositories → models. Routes
  are thin, services own transactions, and repositories never commit.
* **One reusable n8n workflow** does research and LLM analysis for every customer. Each run is
  driven only by the signed webhook payload; nothing customer-specific is hard-coded.
* **PostgreSQL** holds customers, analyses, reports (JSONB), workflow executions, OAuth state,
  encrypted Gmail connections and delivery attempts.
* **Gmail** is reached only by the backend, with the requesting customer's own OAuth token.
* Docker Compose runs: `db`, `api`, `n8n-import` (imports and publishes the workflow), `n8n`,
  `mock-llm`, `mock-google`.

Diagrams: [ARCHITECTURE.md](ARCHITECTURE.md). Schema: [DATABASE.md](DATABASE.md).

## 2. Research sources

* The official websites supplied in the request. The crawler reads robots.txt first and honours it
  (Allow/Disallow, wildcards, Crawl-delay). It discovers same-site pricing, features, product,
  customers, solutions, about and blog pages from the landing page.
* Optional Tavily web search, enabled when `TAVILY_API_KEY` is set.
* No logins, cookies or paywall bypassing. 401/403 and login/checkout pages are recorded as
  "access restricted". HTTP 429 backs off. Max 6 pages per company, at least 1 s between requests.
* **Limitation:** pages rendered only client-side yield little text, and missing data is reported
  as *unavailable*, never guessed.

## 3. LLM approach

* Gemini `generateContent` from n8n. The model is instructed to use only the numbered evidence, cite
  ids on every fact, mark gaps as unavailable, and treat page text as untrusted.
* The backend validates the output with Pydantic (`CompetitiveReport`) and then **enforces
  grounding**:
  1. unknown citations are removed;
  2. uncited facts are dropped;
  3. a numeric price must appear in the cited page, otherwise it is dropped;
  4. unsupported "verified" comparison cells are downgraded to *unavailable*;
  5. company names and websites are overwritten from the stored request.
* Facts and interpretations are separate types; interpretations are labelled
  *(AI interpretation)* in every rendering.
* A Gemini-compatible **mock LLM** is bundled for keyless runs. It is clearly labelled, and its facts
  are real excerpts from the collected evidence.

## 4. Workflow reuse

* A single workflow serves every customer. Customer A and B runs differ only in payload
  (`analysis_id`, `execution_id`, company, competitors, priorities).
* The payload carries **no customer id, no recipient email and no secrets**.
* The backend correlates results by (`execution_id`, `analysis_id`) against its own rows.

## 5. Customer data isolation

* **Identity** comes only from the verified JWT `sub`, and the customer row is reloaded on every
  request.
* **Request bodies** are strict (`extra="forbid"`): smuggled `customer_id`, `sender_email`, `from`
  or `email_connection_id` fields are rejected with 422.
* **Every customer-facing query** filters on `customer_id`. Another customer's resource returns
  **404**, the same as a missing one.
* **Machine callbacks** (n8n, OAuth) never carry ownership:
  * n8n results take the owner from the stored execution and analysis;
  * the OAuth callback takes the owner from the stored, single-use state.
* A Gmail address can be actively connected to only one customer (partial unique index).

## 6. Sender and recipient handling

* **Sender** = `email_connections WHERE customer_id = <JWT customer>`. Its `sender_email` is the
  Google-verified address from the userinfo endpoint, never user input. Gmail's `users/me` is
  bound to the token, so the provider itself enforces that the email comes from that mailbox.
* **Recipient** = the `recipient_email` in the send request, or else the one stored with the
  analysis. It must differ from the sender.
* Each delivery stores a snapshot of sender, recipient, subject, status, provider message id,
  error and timestamps.

## 7. Credential protection

* **OAuth tokens:** encrypted at rest with Fernet (`CREDENTIALS_ENCRYPTION_KEY`; comma-separated keys
  allow rotation). They are decrypted only in memory, for a refresh or a send.
* **OAuth state:** only its SHA-256 hash is stored. The PKCE verifier is stored encrypted. States
  expire after 10 minutes and are single-use.
* **Scopes are minimal:** `gmail.send` plus `openid email`, with no mailbox read access.
* **Responses and logs:** API responses expose connection metadata only. Tokens are sent in headers
  or form bodies, never in URLs. httpx request logging is silenced. Tests assert that no token or
  client secret appears in any response or log line.
* **Secrets:** `.env` is git-ignored, and the exported n8n workflow reads its secrets from n8n's
  environment, so the export contains none.
* **Disconnect** revokes the grant at Google and deletes stored tokens. A grant found to be revoked
  is wiped and the connection marked `ERROR`.
* **Workflow traffic** is HMAC-SHA256 signed in both directions, with a direction-bound purpose,
  a 5-minute replay window and idempotent handling.

## 8. Error and status handling

| Area | States | Failure handling |
|---|---|---|
| Analysis | QUEUED → RUNNING → COMPLETED / FAILED | dispatch retries (connect errors, 429/5xx); `research_failed`, `llm_unavailable`, `report_validation_failed`; error workflow → `workflow_error`; watchdog → `workflow_timeout` |
| Workflow execution | PENDING → TRIGGERED → SUCCEEDED / FAILED | duplicate/late callbacks → `duplicate_ignored` |
| Email delivery | PENDING → SENDING → SENT / FAILED | SENT only with a provider message id; `gmail_auth_revoked`, `gmail_rejected`, `gmail_unavailable`, `gmail_timeout`; one refresh + retry on 401; watchdog → `delivery_outcome_unknown` |
| Gmail connection | ACTIVE / ERROR / REVOKED | `invalid_grant` → ERROR plus wiped tokens; sending refused (`email_connection_invalid`) until reconnect |

Analysis completion and email delivery are separate: `GET /analyses/{id}` returns both, so an
analysis can be `COMPLETED` while its email delivery is `FAILED`.

## 9. Google OAuth testing-mode limits (real Gmail)

* With the consent screen in **Testing** status, only listed test users (max 100) can authorize.
* `gmail.send` is a *sensitive* scope: unverified apps show an "unverified app" warning, and
  refresh tokens **expire after 7 days**. The backend then sees `invalid_grant`, marks the
  connection `ERROR` and asks the customer to reconnect.
* Publishing for general use requires Google's app verification. That is out of scope for a PoC.
