from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import AnalysisStatus

if TYPE_CHECKING:
    from app.models.analysis_report import AnalysisReport
    from app.models.customer import Customer
    from app.models.email_delivery import EmailDelivery
    from app.models.workflow_execution import WorkflowExecution


class AnalysisRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One competitive-analysis run: the customer's company vs. exactly two competitors.

    ``status`` tracks only the analysis itself; email delivery has its own table/status.
    """

    __tablename__ = "analysis_requests"
    __table_args__ = (
        Index("ix_analysis_requests_customer_created", "customer_id", "created_at"),
        Index("ix_analysis_requests_customer_status", "customer_id", "status"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )

    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_website: Mapped[str | None] = mapped_column(String(2048))
    company_description: Mapped[str | None] = mapped_column(Text)

    competitor_1_name: Mapped[str] = mapped_column(String(200), nullable=False)
    competitor_1_website: Mapped[str] = mapped_column(String(2048), nullable=False)
    competitor_2_name: Mapped[str] = mapped_column(String(200), nullable=False)
    competitor_2_website: Mapped[str] = mapped_column(String(2048), nullable=False)

    priorities: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    recipient_email: Mapped[str] = mapped_column(String(320), nullable=False)

    status: Mapped[AnalysisStatus] = mapped_column(
        str_enum(AnalysisStatus, "analysis_status"),
        nullable=False,
        default=AnalysisStatus.QUEUED,
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="analyses")
    report: Mapped[AnalysisReport | None] = relationship(
        back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True
    )
    workflow_executions: Mapped[list[WorkflowExecution]] = relationship(
        back_populates="analysis",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="WorkflowExecution.created_at",
    )
    email_deliveries: Mapped[list[EmailDelivery]] = relationship(
        back_populates="analysis",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="EmailDelivery.created_at",
    )
