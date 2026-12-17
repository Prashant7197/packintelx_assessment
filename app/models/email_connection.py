from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import EmailConnectionStatus, EmailProvider

if TYPE_CHECKING:
    from app.models.customer import Customer


class EmailConnection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A customer's own connected mailbox, used as the sender for that customer's reports.

    ``encrypted_credentials`` holds the Fernet-encrypted OAuth token bundle (access token, refresh
    token, expiry, scopes). It is never serialised into API responses, logs or workflow inputs.
    ``sender_email`` is the Google-verified address of the connected account (from the userinfo
    endpoint, never from user input), so it is the only possible sender for this customer.
    """

    __tablename__ = "email_connections"
    __table_args__ = (
        # One connection per provider per customer keeps sender selection unambiguous.
        UniqueConstraint("customer_id", "provider", name="uq_email_connections_customer_provider"),
        Index("ix_email_connections_customer_status", "customer_id", "status"),
        # A mailbox can be actively connected to at most ONE customer (no shared senders).
        Index(
            "uq_email_connections_active_sender",
            "provider",
            "sender_email",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[EmailProvider] = mapped_column(
        str_enum(EmailProvider, "email_provider"), nullable=False
    )
    sender_email: Mapped[str | None] = mapped_column(String(320))
    status: Mapped[EmailConnectionStatus] = mapped_column(
        str_enum(EmailConnectionStatus, "email_connection_status"),
        nullable=False,
        default=EmailConnectionStatus.PENDING,
    )
    encrypted_credentials: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[list[str] | None] = mapped_column(JSONType)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_account_id: Mapped[str | None] = mapped_column(String(255))  # Google "sub"
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(String(500))

    customer: Mapped[Customer] = relationship(back_populates="email_connections")

    def __repr__(self) -> str:  # never include credentials
        return f"<EmailConnection id={self.id} provider={self.provider} status={self.status}>"
