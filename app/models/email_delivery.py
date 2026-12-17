from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import EmailDeliveryStatus

if TYPE_CHECKING:
    from app.models.analysis_request import AnalysisRequest
    from app.models.email_connection import EmailConnection


class EmailDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An attempt to email a report FROM the customer's connected account TO the recipient.

    ``sender_email`` / ``recipient_email`` are snapshotted so the audit trail survives later
    changes to the connection. ``status`` becomes ``SENT`` only after the provider confirmed the
    submission and returned a message id; any other outcome is ``FAILED`` with an error code.
    """

    __tablename__ = "email_deliveries"
    __table_args__ = (
        Index("ix_email_deliveries_analysis_created", "analysis_id", "created_at"),
        Index("ix_email_deliveries_customer_status", "customer_id", "status"),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_requests.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    email_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_connections.id", ondelete="SET NULL"), index=True
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="GMAIL")
    sender_email: Mapped[str | None] = mapped_column(String(320))
    recipient_email: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[EmailDeliveryStatus] = mapped_column(
        str_enum(EmailDeliveryStatus, "email_delivery_status"),
        nullable=False,
        default=EmailDeliveryStatus.PENDING,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(256))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    sending_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    analysis: Mapped[AnalysisRequest] = relationship(back_populates="email_deliveries")
    email_connection: Mapped[EmailConnection | None] = relationship()
