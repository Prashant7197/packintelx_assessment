from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, String, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.analysis_request import AnalysisRequest
    from app.models.email_connection import EmailConnection


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A tenant of the system. Every other business record is owned by exactly one customer."""

    __tablename__ = "customers"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )

    email_connections: Mapped[list[EmailConnection]] = relationship(
        back_populates="customer", cascade="all, delete-orphan", passive_deletes=True
    )
    analyses: Mapped[list[AnalysisRequest]] = relationship(
        back_populates="customer", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:  # never include the password hash
        return f"<Customer id={self.id}>"
