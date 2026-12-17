from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.analysis_request import AnalysisRequest


class AnalysisReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The generated report for an analysis (1:1). Stores structured JSON and a readable form."""

    __tablename__ = "analysis_reports"

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_requests.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # Denormalised owner for single-predicate isolation checks.
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )

    structured_data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    markdown_content: Mapped[str] = mapped_column(Text, nullable=False)
    html_content: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    llm_provider: Mapped[str | None] = mapped_column(String(64))
    llm_model: Mapped[str | None] = mapped_column(String(128))
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1.0")
    # Grounding/quality results, research statistics and workflow identifiers.
    report_metadata: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    analysis: Mapped[AnalysisRequest] = relationship(back_populates="report")
