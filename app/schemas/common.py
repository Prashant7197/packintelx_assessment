from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class StrictInputModel(BaseModel):
    """Request bodies reject unknown fields (e.g. a smuggled ``customer_id``)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Page(APIModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


# Reusable OpenAPI documentation for error responses.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Missing, invalid or expired token"},
    404: {"model": ErrorResponse, "description": "Not found (or not owned by the caller)"},
    422: {"model": ErrorResponse, "description": "Validation error"},
}
