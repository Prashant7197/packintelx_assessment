from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import EmailProvider


class OAuthState(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A pending OAuth authorization started by an authenticated customer.

    The browser-facing ``state`` value is never stored, only its SHA-256 hash. The PKCE
    ``code_verifier`` is stored encrypted. A state is single-use (``consumed_at``) and expires
    after ``OAUTH_STATE_TTL_SECONDS``. The callback has no JWT, so this row is the only link
    between the Google redirect and the customer who started the flow (CSRF protection).
    """

    __tablename__ = "oauth_states"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[EmailProvider] = mapped_column(
        str_enum(EmailProvider, "oauth_state_provider"), nullable=False
    )
    state_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    code_verifier_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    login_hint: Mapped[str | None] = mapped_column(String(320))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
