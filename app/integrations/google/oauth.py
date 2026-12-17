"""Google OAuth 2.0 client (Authorization Code flow + PKCE) for per-customer Gmail connections.

Scopes are minimal: ``gmail.send`` (send only; no mailbox read access) plus ``openid email`` to
learn which Google account was connected. Tokens travel only in request/response bodies and
headers, never in URLs, and are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.utils.time import utcnow

GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = ("openid", "https://www.googleapis.com/auth/userinfo.email", GMAIL_SEND_SCOPE)

ClientFactory = Callable[[], httpx.AsyncClient]


class OAuthError(Exception):
    """Provider-side OAuth failure with a stable, client-safe ``code``."""

    def __init__(self, code: str, message: str, *, revoked: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.revoked = revoked  # refresh token invalid/revoked: the customer must reconnect


@dataclass(slots=True)
class TokenSet:
    access_token: str = field(repr=False)
    expires_at: datetime
    scopes: list[str]
    refresh_token: str | None = field(default=None, repr=False)
    token_type: str = "Bearer"

    def to_storage(self) -> dict:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at.isoformat(),
            "scopes": self.scopes,
            "token_type": self.token_type,
        }

    @classmethod
    def from_storage(cls, data: dict) -> TokenSet:
        return cls(
            access_token=data["access_token"],
            refresh_token=data.get("refresh_token"),
            expires_at=datetime.fromisoformat(data["expires_at"]),
            scopes=list(data.get("scopes") or []),
            token_type=data.get("token_type", "Bearer"),
        )

    def expires_within(self, seconds: int) -> bool:
        return self.expires_at <= utcnow() + timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class GoogleIdentity:
    email: str
    email_verified: bool
    subject: str | None


def new_state() -> str:
    return secrets.token_urlsafe(32)


def hash_state(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


class GoogleOAuthClient:
    def __init__(self, settings: Settings, client_factory: ClientFactory | None = None) -> None:
        if not settings.gmail_enabled or settings.google_oauth_client_secret is None:
            raise ValueError("Gmail OAuth is not configured")
        self.s = settings
        self._secret = settings.google_oauth_client_secret.get_secret_value()
        timeout = settings.google_http_timeout_seconds
        self._client_factory = client_factory or (lambda: httpx.AsyncClient(timeout=timeout))

    # ------------------------------------------------------------------ authorize URL

    def authorization_url(self, state: str, code_challenge: str, login_hint: str | None) -> str:
        params = {
            "client_id": self.s.google_oauth_client_id,
            "redirect_uri": self.s.google_oauth_redirect_uri,  # fixed server-side: no open redirect
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",  # ask for a refresh token
            "prompt": "consent select_account",  # always return a refresh token, choose account
            "include_granted_scopes": "false",
        }
        if login_hint:
            params["login_hint"] = login_hint
        return f"{self.s.google_oauth_authorize_url}?{urlencode(params)}"

    # ------------------------------------------------------------------ token endpoint

    async def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": self.s.google_oauth_redirect_uri,
            },
            failure_code="gmail_code_exchange_failed",
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        tokens = await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            failure_code="gmail_token_refresh_failed",
        )
        tokens.refresh_token = tokens.refresh_token or refresh_token  # Google usually omits it
        return tokens

    async def _token_request(self, data: dict, *, failure_code: str) -> TokenSet:
        payload = {**data, "client_id": self.s.google_oauth_client_id, "client_secret": self._secret}
        try:
            async with self._client_factory() as client:
                response = await client.post(
                    self.s.google_oauth_token_url, data=payload, headers={"Accept": "application/json"}
                )
        except httpx.HTTPError as exc:
            raise OAuthError("gmail_provider_unavailable", f"Google token endpoint unreachable ({type(exc).__name__}).") from exc

        body = _json(response)
        if response.status_code != 200:
            error = str(body.get("error", "")) if isinstance(body, dict) else ""
            if error == "invalid_grant":
                raise OAuthError(
                    "gmail_auth_revoked",
                    "The Gmail authorization has expired or was revoked. Please reconnect Gmail.",
                    revoked=True,
                )
            if error in {"invalid_client", "unauthorized_client"}:
                raise OAuthError("gmail_client_misconfigured", "The Google OAuth client is misconfigured.")
            if response.status_code >= 500:
                raise OAuthError("gmail_provider_unavailable", f"Google returned HTTP {response.status_code}.")
            raise OAuthError(failure_code, f"Google rejected the token request ({error or response.status_code}).")

        if not isinstance(body, dict) or not body.get("access_token"):
            raise OAuthError(failure_code, "Google returned no access token.")
        return TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
            expires_at=utcnow() + timedelta(seconds=int(body.get("expires_in", 3600))),
            scopes=str(body.get("scope", "")).split(),
            token_type=body.get("token_type", "Bearer"),
        )

    # ------------------------------------------------------------------ identity / revoke

    async def fetch_identity(self, access_token: str) -> GoogleIdentity:
        try:
            async with self._client_factory() as client:
                response = await client.get(
                    self.s.google_userinfo_url, headers={"Authorization": f"Bearer {access_token}"}
                )
        except httpx.HTTPError as exc:
            raise OAuthError("gmail_provider_unavailable", "Google userinfo endpoint unreachable.") from exc
        body = _json(response)
        if response.status_code != 200 or not isinstance(body, dict) or not body.get("email"):
            raise OAuthError("gmail_identity_unavailable", "Could not determine the connected Gmail address.")
        return GoogleIdentity(
            email=str(body["email"]).strip().lower(),
            email_verified=bool(body.get("email_verified")),
            subject=str(body["sub"]) if body.get("sub") else None,
        )

    async def revoke(self, token: str) -> bool:
        """Revoke at Google. Revoking the refresh token also invalidates its access tokens."""
        try:
            async with self._client_factory() as client:
                response = await client.post(
                    self.s.google_oauth_revoke_url,
                    data={"token": token},  # form body, not query string (keeps it out of URL logs)
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
        except httpx.HTTPError:
            return False
        # 400 invalid_token = already revoked/expired: the goal (no valid grant) is met.
        return response.status_code in (200, 400)


def _json(response: httpx.Response) -> dict | list | None:
    try:
        return response.json()
    except ValueError:
        return None
