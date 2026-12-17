"""Local stand-in for Google OAuth 2.0 + Gmail API (testing/demo only, NOT Google).

Implements the subset PackIntel uses, with the same request/response shapes:

* ``GET  /o/oauth2/v2/auth``      consent page (choose account, allow/deny, untick scopes)
* ``POST /o/oauth2/v2/approve``   consent decision -> 302 to redirect_uri with code/state or error
* ``POST /token``                 authorization_code (+PKCE S256) and refresh_token grants
* ``POST /revoke``                revoke a token (revokes the whole grant, like Google)
* ``GET  /v1/userinfo``           OpenID userinfo for the token's account
* ``POST /gmail/v1/users/me/messages/send``  Gmail send; the authenticated account is the sender

Mock-only admin endpoints (evidence + failure simulation):

* ``GET  /mock/outbox``                              messages "sent", with authenticated sender
* ``POST /mock/accounts/{email}/revoke``             user removes app access in their Google account
* ``POST /mock/accounts/{email}/expire-access-tokens`` force the refresh path
* ``POST /mock/fail-next?status=503&count=1``        next Gmail sends fail with that status
* Recipients on a domain containing ``reject`` or ending ``.invalid`` -> HTTP 400 (bad recipient)
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import secrets
import time
from email import message_from_bytes
from email.utils import parseaddr
from urllib.parse import parse_qs, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

CLIENT_ID = os.environ.get("MOCK_GOOGLE_CLIENT_ID", "mock-client-id.apps.googleusercontent.com")
CLIENT_SECRET = os.environ.get("MOCK_GOOGLE_CLIENT_SECRET", "mock-client-secret")
REDIRECT_URIS = {
    u.strip()
    for u in os.environ.get(
        "MOCK_GOOGLE_REDIRECT_URIS", "http://localhost:8000/api/v1/email-connections/gmail/callback"
    ).split(",")
    if u.strip()
}
ACCESS_TTL = int(os.environ.get("MOCK_ACCESS_TOKEN_TTL", "3600"))
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"

app = FastAPI(title="Mock Google OAuth + Gmail (testing only)")

# In-memory state (a fresh container = fresh Google).
CODES: dict[str, dict] = {}
GRANTS: dict[str, dict] = {}  # refresh_token -> {email, sub, scopes, revoked}
ACCESS: dict[str, dict] = {}  # access_token -> {refresh_token, expires_at}
OUTBOX: list[dict] = []
FAIL_NEXT: dict[str, int] = {"status": 0, "count": 0}


def reset() -> None:
    for store in (CODES, GRANTS, ACCESS):
        store.clear()
    OUTBOX.clear()
    FAIL_NEXT.update(status=0, count=0)


async def _form(request: Request) -> dict[str, list[str]]:
    return parse_qs((await request.body()).decode(), keep_blank_values=True)


def _first(form: dict[str, list[str]], key: str) -> str:
    return (form.get(key) or [""])[0]


def _sub(email: str) -> str:
    return str(int(hashlib.sha256(email.encode()).hexdigest()[:15], 16))


def _issue_access(refresh_token: str) -> tuple[str, int]:
    token = "ya29.mock-" + secrets.token_urlsafe(24)
    ACCESS[token] = {"refresh_token": refresh_token, "expires_at": time.time() + ACCESS_TTL}
    return token, ACCESS_TTL


def _grant_for_bearer(request: Request) -> dict | None:
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    info = ACCESS.get(token)
    if not info or info["expires_at"] < time.time():
        return None
    grant = GRANTS.get(info["refresh_token"])
    return grant if grant and not grant["revoked"] else None


def _gerror(status: int, message: str, reason: str) -> JSONResponse:
    return JSONResponse({"error": {"code": status, "message": message, "status": reason}}, status_code=status)


# --------------------------------------------------------------------------- OAuth


@app.get("/o/oauth2/v2/auth", response_class=HTMLResponse)
async def authorize(request: Request) -> HTMLResponse:
    q = request.query_params
    problems = []
    if q.get("client_id") != CLIENT_ID:
        problems.append("invalid client_id")
    if q.get("redirect_uri") not in REDIRECT_URIS:
        problems.append("redirect_uri_mismatch")
    if q.get("response_type") != "code":
        problems.append("unsupported response_type")
    if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
        problems.append("PKCE S256 required")
    if problems:
        return HTMLResponse(f"<h1>Error 400</h1><p>{html.escape(', '.join(problems))}</p>", status_code=400)

    scopes = (q.get("scope") or "").split()
    hidden = "".join(
        f'<input type="hidden" name="{k}" value="{html.escape(v, quote=True)}">'
        for k, v in q.items() if k != "scope"
    )
    boxes = "".join(
        f'<label><input type="checkbox" name="scope" value="{html.escape(s, quote=True)}" checked> {html.escape(s)}</label><br>'
        for s in scopes
    )
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Mock Google - Sign in</title></head>
<body style="font-family:system-ui;max-width:520px;margin:48px auto">
<p style="background:#fef3c7;padding:8px">MOCK Google OAuth (local testing) - not accounts.google.com</p>
<h1>Choose an account</h1>
<form method="post" action="/o/oauth2/v2/approve">{hidden}
<label>Google account email <input name="email" value="{html.escape(q.get('login_hint') or '', quote=True)}" required></label>
<h3>PackIntel wants to:</h3>{boxes}
<button name="decision" value="allow">Allow</button>
<button name="decision" value="deny">Cancel</button>
</form></body></html>"""
    return HTMLResponse(page)


@app.post("/o/oauth2/v2/approve")
async def approve(request: Request) -> RedirectResponse:
    f = await _form(request)
    redirect_uri, state = _first(f, "redirect_uri"), _first(f, "state")
    if redirect_uri not in REDIRECT_URIS:
        return HTMLResponse("redirect_uri_mismatch", status_code=400)
    if _first(f, "decision") != "allow":
        return RedirectResponse(f"{redirect_uri}?{urlencode({'error': 'access_denied', 'state': state})}", 302)
    email = _first(f, "email").strip().lower()
    code = "4/mock-" + secrets.token_urlsafe(24)
    CODES[code] = {
        "client_id": _first(f, "client_id"),
        "redirect_uri": redirect_uri,
        "challenge": _first(f, "code_challenge"),
        "email": email,
        "scopes": f.get("scope", []),
        "expires_at": time.time() + 120,
        "used": False,
    }
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state, 'scope': ' '.join(f.get('scope', []))})}", 302)


@app.post("/token")
async def token(request: Request) -> JSONResponse:
    f = await _form(request)
    if _first(f, "client_id") != CLIENT_ID or _first(f, "client_secret") != CLIENT_SECRET:
        return JSONResponse({"error": "invalid_client"}, status_code=401)
    grant_type = _first(f, "grant_type")

    if grant_type == "authorization_code":
        entry = CODES.get(_first(f, "code"))
        if not entry or entry["used"] or entry["expires_at"] < time.time():
            return JSONResponse({"error": "invalid_grant", "error_description": "Bad code"}, status_code=400)
        entry["used"] = True
        if entry["redirect_uri"] != _first(f, "redirect_uri"):
            return JSONResponse({"error": "invalid_grant", "error_description": "redirect_uri mismatch"}, status_code=400)
        verifier = _first(f, "code_verifier")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge != entry["challenge"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)
        refresh = "1//mock-" + secrets.token_urlsafe(32)
        GRANTS[refresh] = {"email": entry["email"], "sub": _sub(entry["email"]), "scopes": entry["scopes"], "revoked": False}
        access, ttl = _issue_access(refresh)
        return JSONResponse({"access_token": access, "expires_in": ttl, "refresh_token": refresh,
                             "scope": " ".join(entry["scopes"]), "token_type": "Bearer"})

    if grant_type == "refresh_token":
        refresh = _first(f, "refresh_token")
        grant = GRANTS.get(refresh)
        if not grant or grant["revoked"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "Token has been expired or revoked."}, status_code=400)
        access, ttl = _issue_access(refresh)
        return JSONResponse({"access_token": access, "expires_in": ttl, "scope": " ".join(grant["scopes"]), "token_type": "Bearer"})

    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


@app.post("/revoke")
async def revoke(request: Request) -> JSONResponse:
    tok = _first(await _form(request), "token")
    refresh = tok if tok in GRANTS else (ACCESS.get(tok) or {}).get("refresh_token")
    if not refresh or refresh not in GRANTS or GRANTS[refresh]["revoked"]:
        return JSONResponse({"error": "invalid_token"}, status_code=400)
    GRANTS[refresh]["revoked"] = True
    return JSONResponse({})


@app.get("/v1/userinfo")
async def userinfo(request: Request) -> JSONResponse:
    grant = _grant_for_bearer(request)
    if grant is None:
        return JSONResponse({"error": "invalid_token"}, status_code=401)
    return JSONResponse({"sub": grant["sub"], "email": grant["email"], "email_verified": True})


# --------------------------------------------------------------------------- Gmail


@app.post("/gmail/v1/users/me/messages/send")
async def gmail_send(request: Request) -> JSONResponse:
    grant = _grant_for_bearer(request)
    if grant is None:
        return _gerror(401, "Request had invalid authentication credentials.", "UNAUTHENTICATED")
    if GMAIL_SEND not in grant["scopes"]:
        return _gerror(403, "Request had insufficient authentication scopes.", "PERMISSION_DENIED")
    if FAIL_NEXT["count"] > 0:
        FAIL_NEXT["count"] -= 1
        return _gerror(FAIL_NEXT["status"], "Simulated Gmail failure (mock).", "UNAVAILABLE")

    body = await request.json()
    try:
        raw = base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4))
        msg = message_from_bytes(raw)
    except Exception:
        return _gerror(400, "Invalid raw message.", "INVALID_ARGUMENT")
    to = parseaddr(msg.get("To", ""))[1].lower()
    domain = to.rpartition("@")[2]
    if not to or "reject" in domain or domain.endswith(".invalid"):
        return _gerror(400, "Invalid To header", "INVALID_ARGUMENT")

    message_id = secrets.token_hex(8)
    OUTBOX.append({
        "id": message_id,
        "threadId": message_id,
        "authenticated_sender": grant["email"],  # who Gmail actually sends as
        "from_header": parseaddr(msg.get("From", ""))[1].lower(),
        "to": to,
        "subject": msg.get("Subject"),
        "analysis_id": msg.get("X-PackIntel-Analysis-Id"),
        "delivery_id": msg.get("X-PackIntel-Delivery-Id"),
        "attachments": [p.get_filename() for p in msg.walk() if p.get_filename()],
        "size_bytes": len(raw),
        "received_at": time.time(),
    })
    return JSONResponse({"id": message_id, "threadId": message_id, "labelIds": ["SENT"]})


# --------------------------------------------------------------------------- mock admin


@app.get("/mock/outbox")
async def outbox(account: str | None = None) -> list[dict]:
    return [m for m in OUTBOX if account is None or m["authenticated_sender"] == account.lower()]


@app.post("/mock/accounts/{email}/revoke")
async def revoke_account(email: str) -> dict:
    n = 0
    for grant in GRANTS.values():
        if grant["email"] == email.lower() and not grant["revoked"]:
            grant["revoked"] = True
            n += 1
    return {"revoked_grants": n}


@app.post("/mock/accounts/{email}/expire-access-tokens")
async def expire_tokens(email: str) -> dict:
    n = 0
    for info in ACCESS.values():
        grant = GRANTS.get(info["refresh_token"])
        if grant and grant["email"] == email.lower():
            info["expires_at"] = 0
            n += 1
    return {"expired_access_tokens": n}


@app.post("/mock/fail-next")
async def fail_next(status: int = 503, count: int = 1) -> dict:
    FAIL_NEXT.update(status=status, count=count)
    return dict(FAIL_NEXT)


@app.post("/mock/reset")
async def mock_reset() -> dict:
    reset()
    return {"reset": True}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
