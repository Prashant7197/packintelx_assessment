from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import WorkflowExecutionStatus

if TYPE_CHECKING:
    from app.models.analysis_request import AnalysisRequest


class WorkflowExecution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One attempt to run the reusable n8n workflow for an analysis.

    Callbacks are authenticated by HMAC signature and matched on (execution id, analysis id);
    the owning customer is taken from this row, never from callback data. Once the execution
    reaches a terminal state, further callbacks are acknowledged and ignored (idempotency).
    """

    __tablename__ = "workflow_executions"
    __table_args__ = (
        Index("ix_workflow_executions_analysis_created", "analysis_id", "created_at"),
        Index("ix_workflow_executions_status_triggered", "status", "triggered_at"),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_requests.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )

    workflow_name: Mapped[str] = mapped_column(String(128), nullable=False)
    external_execution_id: Mapped[str | None] = mapped_column(String(128), index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[WorkflowExecutionStatus] = mapped_column(
        str_enum(WorkflowExecutionStatus, "workflow_execution_status"),
        nullable=False,
        default=WorkflowExecutionStatus.PENDING,
    )
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    callback_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duplicate_callbacks: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(1000))

    analysis: Mapped[AnalysisRequest] = relationship(back_populates="workflow_executions")
