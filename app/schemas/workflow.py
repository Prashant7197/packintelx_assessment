"""Payloads exchanged with the n8n workflow."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.report import EvidenceItem

ErrorCode = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,64}$")]


class CallbackError(BaseModel):
    code: ErrorCode
    message: Annotated[str, Field(max_length=1000)] = "The analysis workflow failed."
    stage: Annotated[str, Field(max_length=64)] | None = None


class LlmInfo(BaseModel):
    provider: Annotated[str, Field(max_length=64)] = "unknown"
    model: Annotated[str, Field(max_length=128)] | None = None


class WorkflowCallback(BaseModel):
    """Result posted by n8n to ``POST /api/v1/workflows/n8n/callback`` (HMAC-signed).

    Ownership is NOT part of this payload: the customer is resolved from the stored
    ``WorkflowExecution`` row, never from callback data.
    """

    model_config = ConfigDict(extra="ignore")

    analysis_id: uuid.UUID
    execution_id: uuid.UUID
    n8n_execution_id: Annotated[str, Field(max_length=128)] | None = None
    status: Literal["completed", "failed"]
    report: dict[str, Any] | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=300)
    research_summary: dict[str, Any] | None = None
    llm: LlmInfo | None = None
    error: CallbackError | None = None


class WorkflowErrorNotice(BaseModel):
    """Posted by the n8n *error workflow* when the main workflow crashes (signed, purpose=error).

    It only knows n8n's execution id; the backend maps it to the stored execution.
    """

    model_config = ConfigDict(extra="ignore")

    n8n_execution_id: Annotated[str, Field(min_length=1, max_length=128)]
    failed_node: Annotated[str, Field(max_length=200)] | None = None
    message: Annotated[str, Field(max_length=2000)] | None = None


class CallbackAck(BaseModel):
    result: Literal["accepted", "duplicate_ignored", "report_rejected", "ignored"]
    analysis_status: str
    detail: str | None = None
