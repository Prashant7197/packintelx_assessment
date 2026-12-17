"""JWT access-token creation and strict validation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.utils.time import utcnow

ACCESS_TOKEN_TYPE = "access"


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    expires_at: datetime
    expires_in: int  # seconds


@dataclass(frozen=True, slots=True)
class TokenClaims:
    customer_id: uuid.UUID
    token_id: str
    expires_at: datetime


def create_access_token(customer_id: uuid.UUID, settings: Settings) -> IssuedToken:
    now = utcnow()
    lifetime = timedelta(minutes=settings.jwt_access_token_expire_minutes)
    expires_at = now + lifetime
    payload = {
        "sub": str(customer_id),
        "type": ACCESS_TOKEN_TYPE,
        "iat": now,
        "nbf": now,
        "exp": expires_at,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(
        payload, settings.jwt_secret_key.get_secret_value(), algorithm=settings.jwt_algorithm
    )
    return IssuedToken(token=token, expires_at=expires_at, expires_in=int(lifetime.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> TokenClaims:
    """Validate signature, algorithm, expiry, issuer, audience and token type.

    Any failure raises a generic ``AuthenticationError`` (no detail on *why*, by design).
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],  # pinned: rejects "none"/alg-confusion
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud", "jti"]},
        )
        if payload.get("type") != ACCESS_TOKEN_TYPE:
            raise AuthenticationError()
        return TokenClaims(
            customer_id=uuid.UUID(payload["sub"]),
            token_id=payload["jti"],
            expires_at=datetime.fromtimestamp(payload["exp"], tz=utcnow().tzinfo),
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired.", code="token_expired") from exc
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise AuthenticationError() from exc
