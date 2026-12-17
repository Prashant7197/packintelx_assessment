# Database schema

PostgreSQL 16, managed with Alembic (`alembic/versions/`):

| Revision | Content |
|---|---|
| `a56d45bbf988` | initial schema: customers, email_connections, analysis_requests, analysis_reports, workflow_executions, email_deliveries |
| `6bedc49c089f` | workflow callback tracking, report metadata/schema version |
| `f7a1de6872db` | oauth_states, connection lifecycle columns, active-sender uniqueness, delivery timestamps |

**Why PostgreSQL:**
- the data is relational and ownership-centric;
- foreign keys, unique and partial unique indexes, CHECK constraints and row locks (`FOR UPDATE`,
  `SKIP LOCKED`) enforce isolation, idempotency and valid states in the database itself;
- `JSONB` stores the structured report and evidence without a second datastore.

```mermaid
erDiagram
    customers ||--o{ email_connections : owns
    customers ||--o{ oauth_states : starts
    customers ||--o{ analysis_requests : owns
    analysis_requests ||--o| analysis_reports : produces
    analysis_requests ||--o{ workflow_executions : "runs as"
    analysis_requests ||--o{ email_deliveries : "delivered by"
    email_connections ||--o{ email_deliveries : "sent via"

    customers {
        uuid id PK
        varchar email UK
        varchar hashed_password "Argon2id"
        varchar full_name
        bool is_active
    }
    oauth_states {
        uuid id PK
        uuid customer_id FK
        varchar state_hash UK "sha256(state)"
        text code_verifier_encrypted "Fernet"
        timestamptz expires_at
        timestamptz consumed_at "single use"
    }
    email_connections {
        uuid id PK
        uuid customer_id FK
        varchar provider "GMAIL"
        varchar sender_email "Google-verified"
        varchar status "PENDING|ACTIVE|REVOKED|ERROR"
        text encrypted_credentials "Fernet(tokens)"
        jsonb scopes
        timestamptz token_expires_at
        varchar provider_account_id "Google sub"
        timestamptz connected_at
        timestamptz revoked_at
        timestamptz last_used_at
        varchar last_error_code
    }
    analysis_requests {
        uuid id PK
        uuid customer_id FK
        varchar company_name
        varchar company_website
        text company_description
        varchar competitor_1_name
        varchar competitor_1_website
        varchar competitor_2_name
        varchar competitor_2_website
        jsonb priorities
        varchar recipient_email
        varchar status "QUEUED|RUNNING|COMPLETED|FAILED"
        varchar error_code
        timestamptz started_at
        timestamptz completed_at
    }
    analysis_reports {
        uuid id PK
        uuid analysis_id FK,UK
        uuid customer_id FK
        jsonb structured_data
        text markdown_content
        text html_content
        jsonb sources
        varchar llm_provider
        varchar llm_model
        jsonb report_metadata
    }
    workflow_executions {
        uuid id PK
        uuid analysis_id FK
        uuid customer_id FK
        varchar external_execution_id "n8n id"
        varchar status "PENDING|TRIGGERED|RUNNING|SUCCEEDED|FAILED"
        timestamptz triggered_at
        timestamptz callback_received_at
        int duplicate_callbacks
        varchar error_code
    }
    email_deliveries {
        uuid id PK
        uuid analysis_id FK
        uuid customer_id FK
        uuid email_connection_id FK
        varchar sender_email "snapshot"
        varchar recipient_email
        varchar status "PENDING|SENDING|SENT|FAILED"
        varchar provider_message_id
        varchar error_code
        timestamptz sending_started_at
        timestamptz sent_at
        timestamptz failed_at
    }
```

All tables also have `created_at` / `updated_at` (timezone-aware).

## Constraints that enforce the business rules

| Rule | Enforced by |
|---|---|
| One account per email | `customers.email` unique |
| One Gmail connection per customer | unique (`customer_id`, `provider`) |
| A mailbox is actively connected to at most one customer (no shared senders) | partial unique index `uq_email_connections_active_sender` on (`provider`, `sender_email`) WHERE `status='ACTIVE'` |
| One report per analysis (duplicate callbacks) | `analysis_reports.analysis_id` unique |
| OAuth state single use | `oauth_states.state_hash` unique + `consumed_at` under row lock |
| Valid status values | CHECK constraints on every status column |
| Ownership | `customer_id` FK on every child table; all customer-facing queries filter on it |
| Cleanup | `ON DELETE CASCADE` from customers/analyses; deliveries keep history (`SET NULL` on connection) |

## Indexes

`(customer_id, created_at)` and `(customer_id, status)` on analyses; `(analysis_id, created_at)` on
executions and deliveries; `(status, triggered_at)` for the watchdog; `external_execution_id` for
n8n error notices; `(customer_id, status)` on connections and deliveries.
