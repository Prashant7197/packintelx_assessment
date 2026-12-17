from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    EmailStr,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

from app.models.enums import AnalysisPriority, AnalysisStatus, EmailDeliveryStatus
from app.schemas.common import APIModel, StrictInputModel
from app.utils.text import normalize_email, normalize_host
from app.utils.urls import ensure_public_http_url


def _public_url(value: HttpUrl) -> str:
    return ensure_public_http_url(str(value))


PublicHttpUrl = Annotated[HttpUrl, AfterValidator(_public_url)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


# ----------------------------------------------------------------------------- input


class CompanyInput(StrictInputModel):
    name: Name
    website: PublicHttpUrl | None = None
    description: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _website_or_description(self) -> CompanyInput:
        if not self.website and not (self.description and self.description.strip()):
            raise ValueError("provide a company website or a short description (or both)")
        return self


class CompetitorInput(StrictInputModel):
    name: Name
    website: PublicHttpUrl


class AnalysisCreateRequest(StrictInputModel):
    company: CompanyInput
    competitors: list[CompetitorInput] = Field(min_length=2, max_length=2)
    priorities: list[AnalysisPriority] = Field(default_factory=list, max_length=len(AnalysisPriority))
    recipient_email: EmailStr

    model_config = StrictInputModel.model_config | {
        "json_schema_extra": {
            "examples": [
                {
                    "company": {
                        "name": "Notion",
                        "website": "https://www.notion.com",
                        "description": "All-in-one workspace for notes, docs and projects.",
                    },
                    "competitors": [
                        {"name": "Coda", "website": "https://coda.io"},
                        {"name": "Confluence", "website": "https://www.atlassian.com/software/confluence"},
                    ],
                    "priorities": ["pricing", "features", "positioning"],
                    "recipient_email": "manager.a@example.com",
                }
            ]
        }
    }

    @field_validator("priorities")
    @classmethod
    def _dedupe_priorities(cls, value: list[AnalysisPriority]) -> list[AnalysisPriority]:
        return list(dict.fromkeys(value))

    @field_validator("recipient_email")
    @classmethod
    def _normalize_recipient(cls, value: str) -> str:
        return normalize_email(value)

    @model_validator(mode="after")
    def _distinct_parties(self) -> AnalysisCreateRequest:
        names = [self.company.name.casefold()] + [c.name.casefold() for c in self.competitors]
        if len(set(names)) != len(names):
            raise ValueError("company and competitor names must all be different")
        hosts = [normalize_host(str(c.website)) for c in self.competitors]
        if self.company.website:
            hosts.append(normalize_host(str(self.company.website)))
        if len(set(hosts)) != len(hosts):
            raise ValueError("company and competitor websites must all be different")
        return self


# ---------------------------------------------------------------------------- output


class EmailDeliveryState(StrEnum):
    """Delivery state as exposed by the API; ``NOT_REQUESTED`` when no delivery exists yet."""

    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = EmailDeliveryStatus.PENDING.value
    SENDING = EmailDeliveryStatus.SENDING.value
    SENT = EmailDeliveryStatus.SENT.value
    FAILED = EmailDeliveryStatus.FAILED.value


class CompanyView(APIModel):
    name: str
    website: str | None
    description: str | None


class CompetitorView(APIModel):
    name: str
    website: str


class ErrorInfo(APIModel):
    code: str | None
    message: str | None


class EmailDeliveryView(APIModel):
    status: EmailDeliveryState
    sender_email: str | None = None
    recipient_email: str | None = None
    sent_at: datetime | None = None
    error: ErrorInfo | None = None


class AnalysisLinks(APIModel):
    self: str
    report: str


class AnalysisSummary(APIModel):
    id: uuid.UUID
    status: AnalysisStatus
    company_name: str
    competitor_names: list[str]
    recipient_email: str
    email_delivery_status: EmailDeliveryState
    created_at: datetime
    completed_at: datetime | None


class AnalysisResponse(APIModel):
    id: uuid.UUID
    status: AnalysisStatus
    company: CompanyView
    competitors: list[CompetitorView]
    priorities: list[AnalysisPriority]
    recipient_email: str
    error: ErrorInfo | None
    report_available: bool
    email_delivery: EmailDeliveryView
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    links: AnalysisLinks


class ReportResponse(APIModel):
    report_id: uuid.UUID
    analysis_id: uuid.UUID
    status: AnalysisStatus
    structured_data: dict[str, Any]
    markdown_content: str
    sources: list[dict[str, Any]]
    llm_provider: str | None
    llm_model: str | None
    schema_version: str
    report_metadata: dict[str, Any]
    generated_at: datetime
