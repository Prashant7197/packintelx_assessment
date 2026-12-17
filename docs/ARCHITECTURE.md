# Architecture

## Components

```mermaid
flowchart LR
    subgraph Client["Customer (Postman / curl / script)"]
        C[API client<br/>JWT bearer]
        BR[Browser<br/>OAuth consent]
    end

    subgraph Backend["FastAPI backend (app/)"]
        R[Routes] --> CT[Controllers] --> S[Services] --> RP[Repositories]
        S --> WF[n8n client<br/>HMAC-signed]
        S --> GO[Google OAuth client<br/>PKCE]
        S --> GM[Gmail sender]
        WD[Watchdog<br/>stale runs / stuck deliveries]
    end

    DB[(PostgreSQL)]

    subgraph N8N["n8n (one reusable workflow)"]
        WH[Webhook + HMAC verify] --> CR[Crawl official sites<br/>robots.txt, rate limit]
        CR --> SR[Web search<br/>Tavily, optional]
        SR --> EV[Collect evidence S1..Sn]
        EV --> LLM[LLM analysis<br/>Gemini API]
        LLM --> CB[Signed callback]
        ERR[Error workflow] 
    end

    subgraph Google["Google (or local mock)"]
        OA[OAuth 2.0<br/>consent / token / revoke / userinfo]
        GA[Gmail API<br/>users.me.messages.send]
    end

    WEB[(Public websites)]

    C -- REST + JWT --> R
    BR -- consent --> OA
    OA -- redirect code+state --> R
    RP --> DB
    WF -- trigger --> WH
    CB -- result --> R
    ERR -- crash notice --> R
    CR --> WEB
    LLM --> GEM[(Gemini API / mock-llm)]
    GO --> OA
    GM -- customer's own token --> GA
```

## Sequence: connect Gmail (per customer)

```mermaid
sequenceDiagram
    autonumber
    participant U as Customer (JWT)
    participant API as Backend
    participant DB as PostgreSQL
    participant B as Browser
    participant G as Google OAuth

    U->>API: POST /email-connections/gmail/authorize
    API->>DB: oauth_states(customer_id, sha256(state), enc(PKCE verifier), expires +10 min)
    API-->>U: authorization_url (state, S256 challenge, offline, gmail.send)
    U->>B: open URL
    B->>G: sign in + consent
    G-->>B: 302 redirect_uri?code&state
    B->>API: GET /email-connections/gmail/callback?code&state (no JWT)
    API->>DB: state exists, unexpired, unused → consumed_at=now (single use)
    API->>G: POST /token (code + verifier + client secret)
    G-->>API: access + refresh token, granted scopes
    API->>API: gmail.send granted? else revoke + fail
    API->>G: GET userinfo → verified email (the sender)
    API->>DB: email_connections(customer from STATE, sender_email, enc(tokens), ACTIVE)
    API-->>B: "Gmail connected" page (no tokens)
```

## Sequence: analysis → report → email

```mermaid
sequenceDiagram
    autonumber
    participant U as Customer A (JWT)
    participant API as Backend
    participant N as n8n workflow
    participant G as Gmail API

    U->>API: POST /analyses
    API-->>U: 202 QUEUED
    API->>N: signed trigger (analysis input, no customer id/secrets)
    N-->>API: 202 + n8n execution id → RUNNING
    N->>N: crawl + search + evidence + LLM
    N->>API: signed callback (report + evidence)
    API->>API: validate schema, ground citations, render MD/HTML → COMPLETED
    U->>API: POST /analyses/{id}/send-email {recipient}
    API->>API: owner check, connection WHERE customer_id = A, recipient ≠ sender
    API->>API: delivery PENDING → SENDING (refresh token if needed)
    API->>G: messages.send with A's access token (From = A's verified Gmail)
    G-->>API: message id
    API-->>U: 201 delivery SENT (or 502 FAILED, never SENT)
```

## Why the backend (not n8n) sends the email

The Gmail send happens in the backend, using the customer's token, decrypted only in memory.
Sending from n8n would mean passing refresh/access tokens through workflow inputs and storing them
in n8n's execution history, which the assignment forbids. n8n stays a credential-free research +
LLM engine, and the backend is the only component that ever holds customer credentials.
