"""Customer-specific Gmail connections: OAuth flow, encrypted token storage, refresh, revoke.

OAuth flow (Authorization Code + PKCE)::

    customer (JWT) ── POST /email-connections/gmail/authorize ──► state + PKCE verifier stored
                    ◄── authorization_url (Google consent)          (state hashed, verifier encrypted)
    browser ──► Google consent ──► GET /email-connections/gmail/callback?code&state
                                    │ state: exists, unexpired, unused → consumed (single-use)
                                    │ code + verifier → tokens; scope gmail.send granted?
                                    │ userinfo → verified Gmail address (the only possible sender)
                                    ▼
                    EmailConnection(customer from STATE, ACTIVE, tokens encrypted)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import CredentialCipher, CredentialEncryptionError
from app.core.exceptions import NotFoundError, ServiceUnavailableError
from app.integrations.google.oauth import (
    GMAIL_SEND_SCOPE,
    SCOPES,
    GoogleOAuthClient,
    OAuthError,
    TokenSet,
    hash_state,
    new_pkce_pair,
    new_state,
)
from app.models.customer import Customer
from app.models.email_connection import EmailConnection
from app.models.enums import EmailConnectionStatus, EmailProvider
from app.models.oauth_state import OAuthState
from app.repositories import EmailConnectionRepository, OAuthStateRepository
from app.utils.time import utcnow

logger = logging.getLogger(__name__)
REFRESH_SKEW_SECONDS = 60


class ConnectionUnusableError(Exception):
    """The connection cannot produce a valid access token (customer must reconnect, or transient)."""

    def __init__(self, code: str, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


@dataclass(frozen=True, slots=True)
class ConnectResult:
    success: bool
    sender_email: str | None = None
    error_code: str | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class AuthorizationStart:
    url: str
    expires_at: datetime


class EmailConnectionService:
    def __init__(
        self, session: AsyncSession, settings: Settings, oauth: GoogleOAuthClient | None
    ) -> None:
        self.session = session
        self.settings = settings
        self.oauth = oauth
        self.connections = EmailConnectionRepository(session)
        self.states = OAuthStateRepository(session)
        self._cipher: CredentialCipher | None = None

    # ---------------------------------------------------------------- helpers

    def _require_oauth(self) -> GoogleOAuthClient:
        if self.oauth is None:
            raise ServiceUnavailableError(
                "Gmail integration is not configured on this server.", code="gmail_not_configured"
            )
        return self.oauth

    @property
    def cipher(self) -> CredentialCipher:
        if self._cipher is None:
            key = self.settings.credentials_encryption_key
            if key is None:
                raise ServiceUnavailableError("Credential encryption is not configured.", code="gmail_not_configured")
            self._cipher = CredentialCipher(key.get_secret_value())
        return self._cipher

    def _store_tokens(self, connection: EmailConnection, tokens: TokenSet) -> None:
        connection.encrypted_credentials = self.cipher.encrypt(json.dumps(tokens.to_storage()))
        connection.token_expires_at = tokens.expires_at
        connection.scopes = tokens.scopes

    def _load_tokens(self, connection: EmailConnection) -> TokenSet:
        if not connection.encrypted_credentials:
            raise ConnectionUnusableError("gmail_not_connected", "No stored Gmail credentials. Please reconnect Gmail.")
        try:
            return TokenSet.from_storage(json.loads(self.cipher.decrypt(connection.encrypted_credentials)))
        except (CredentialEncryptionError, ValueError, KeyError) as exc:
            raise ConnectionUnusableError(
                "gmail_credentials_unreadable", "Stored Gmail credentials could not be read. Please reconnect Gmail."
            ) from exc

    @staticmethod
    def _mark_broken(connection: EmailConnection, code: str, message: str) -> None:
        connection.status = EmailConnectionStatus.ERROR
        connection.last_error_code = code
        connection.last_error = message[:500]
        connection.encrypted_credentials = None  # a dead grant is useless; don't keep it around

    # ---------------------------------------------------------------- OAuth flow

    async def start_authorization(self, customer: Customer, login_hint: str | None) -> AuthorizationStart:
        oauth = self._require_oauth()
        state = new_state()
        verifier, challenge = new_pkce_pair()
        expires_at = utcnow() + timedelta(seconds=self.settings.oauth_state_ttl_seconds)
        self.session.add(
            OAuthState(
                customer_id=customer.id,
                provider=EmailProvider.GMAIL,
                state_hash=hash_state(state),
                code_verifier_encrypted=self.cipher.encrypt(verifier),
                login_hint=login_hint,
                expires_at=expires_at,
            )
        )
        await self.session.commit()
        logger.info("Gmail authorization started for customer %s", customer.id)
        return AuthorizationStart(oauth.authorization_url(state, challenge, login_hint), expires_at)

    async def complete_authorization(
        self, *, state: str | None, code: str | None, error: str | None
    ) -> ConnectResult:
        oauth = self._require_oauth()
        if not state:
            return ConnectResult(False, error_code="oauth_invalid_state", message="Missing OAuth state.")

        pending = await self.states.get_by_hash_for_update(hash_state(state))
        now = utcnow()
        if pending is None or pending.consumed_at is not None or _aware(pending.expires_at) <= now:
            await self.session.rollback()
            logger.warning("Rejected OAuth callback with unknown/used/expired state")
            return ConnectResult(
                False, error_code="oauth_invalid_state",
                message="This authorization link is invalid, expired or was already used. Please start again.",
            )
        # Single-use: consume before doing anything else, even if the rest fails.
        pending.consumed_at = now
        customer_id = pending.customer_id
        verifier = self.cipher.decrypt(pending.code_verifier_encrypted)
        await self.session.commit()

        if error:
            code_ = "oauth_access_denied" if error == "access_denied" else "oauth_error"
            return ConnectResult(False, error_code=code_, message=f"Google authorization was not granted ({error}).")
        if not code:
            return ConnectResult(False, error_code="oauth_invalid_request", message="Missing authorization code.")

        try:
            tokens = await oauth.exchange_code(code, verifier)
            if GMAIL_SEND_SCOPE not in tokens.scopes:
                await oauth.revoke(tokens.refresh_token or tokens.access_token)
                return ConnectResult(
                    False, error_code="gmail_scope_missing",
                    message="Permission to send email was not granted. Please allow 'Send email on your behalf'.",
                )
            identity = await oauth.fetch_identity(tokens.access_token)
        except OAuthError as exc:
            logger.warning("Gmail OAuth completion failed for customer %s: %s", customer_id, exc.code)
            return ConnectResult(False, error_code=exc.code, message=exc.message)

        if not identity.email_verified:
            await oauth.revoke(tokens.refresh_token or tokens.access_token)
            return ConnectResult(False, error_code="gmail_email_unverified", message="The Google account email is not verified.")

        holder = await self.connections.get_active_by_sender(identity.email)
        if holder is not None and holder.customer_id != customer_id:
            # Do NOT revoke here: revoking affects the whole Google grant, i.e. the other
            # customer's working connection. Just discard the new tokens.
            logger.warning("Customer %s tried to connect a mailbox owned by another customer", customer_id)
            return ConnectResult(
                False, error_code="gmail_account_in_use",
                message="This Gmail account is already connected to another customer account.",
            )

        connection = await self.connections.get_for_customer(customer_id, lock=True)
        if connection is None:
            connection = EmailConnection(customer_id=customer_id, provider=EmailProvider.GMAIL)
            self.session.add(connection)
        elif connection.sender_email and connection.sender_email != identity.email and connection.encrypted_credentials:
            # Switching mailbox: best-effort revoke of the previous account's grant.
            try:
                old = self._load_tokens(connection)
                await oauth.revoke(old.refresh_token or old.access_token)
            except ConnectionUnusableError:
                pass
        elif connection.sender_email == identity.email and not tokens.refresh_token and connection.encrypted_credentials:
            try:
                tokens.refresh_token = self._load_tokens(connection).refresh_token
            except ConnectionUnusableError:
                pass

        connection.sender_email = identity.email
        connection.provider_account_id = identity.subject
        connection.status = EmailConnectionStatus.ACTIVE
        connection.connected_at = now
        connection.revoked_at = None
        connection.last_error_code = None
        connection.last_error = None
        self._store_tokens(connection, tokens)
        try:
            await self.session.commit()
        except IntegrityError:  # concurrent connect of the same mailbox by another customer
            await self.session.rollback()
            return ConnectResult(False, error_code="gmail_account_in_use",
                                 message="This Gmail account is already connected to another customer account.")
        logger.info("Gmail connected for customer %s (refresh token: %s)", customer_id, bool(tokens.refresh_token))
        return ConnectResult(True, sender_email=identity.email, message="Gmail account connected.")

    # ---------------------------------------------------------------- queries / disconnect

    async def list(self, customer: Customer) -> list[EmailConnection]:
        return list(await self.connections.list_for_customer(customer.id))

    async def disconnect(self, customer: Customer) -> tuple[EmailConnection, bool]:
        connection = await self.connections.get_for_customer(customer.id, lock=True)
        if connection is None or connection.status == EmailConnectionStatus.REVOKED:
            raise NotFoundError("No Gmail connection to disconnect.", code="email_connection_not_found")
        provider_revoked = False
        if connection.encrypted_credentials and self.oauth is not None:
            try:
                tokens = self._load_tokens(connection)
                provider_revoked = await self.oauth.revoke(tokens.refresh_token or tokens.access_token)
            except ConnectionUnusableError:
                provider_revoked = False
        connection.encrypted_credentials = None
        connection.status = EmailConnectionStatus.REVOKED
        connection.revoked_at = utcnow()
        connection.token_expires_at = None
        await self.session.commit()
        logger.info("Gmail disconnected for customer %s (provider revoke ok: %s)", customer.id, provider_revoked)
        return connection, provider_revoked

    # ---------------------------------------------------------------- tokens

    async def access_token_for(self, connection: EmailConnection, *, force_refresh: bool = False) -> str:
        """Valid access token for this connection, refreshing if needed.

        Marks the connection ERROR (and wipes the dead grant) when Google says the refresh token
        is invalid/revoked. Transient provider errors leave the connection untouched.
        """
        tokens = self._load_tokens(connection)
        if not force_refresh and not tokens.expires_within(REFRESH_SKEW_SECONDS):
            return tokens.access_token
        if not tokens.refresh_token:
            self._mark_broken(connection, "gmail_auth_expired", "Gmail access expired and no refresh token is available.")
            await self.session.commit()
            raise ConnectionUnusableError("gmail_auth_expired", "Gmail access expired. Please reconnect Gmail.")
        oauth = self._require_oauth()
        try:
            refreshed = await oauth.refresh(tokens.refresh_token)
        except OAuthError as exc:
            if exc.revoked:
                self._mark_broken(connection, exc.code, exc.message)
                await self.session.commit()
            raise ConnectionUnusableError(exc.code, exc.message, transient=not exc.revoked) from exc
        self._store_tokens(connection, refreshed)
        await self.session.commit()
        logger.info("Refreshed Gmail access token for connection %s", connection.id)
        return refreshed.access_token


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


__all__ = ["SCOPES", "ConnectResult", "ConnectionUnusableError", "EmailConnectionService"]
