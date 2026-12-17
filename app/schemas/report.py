"""Competitive-analysis report contract.

Two kinds of statements are kept strictly apart:

* ``SourcedFact`` – a verifiable claim. MUST cite >= 1 evidence id (``S1``, ``S2`` …) collected by the
  research workflow. Facts whose citations cannot be resolved are removed server-side.
* ``Interpretation`` – AI-generated analysis/opinion. May reference supporting evidence, but is
  always labelled as interpretation in API output and rendered reports.

Missing information is represented explicitly (``status="unavailable"``) instead of being guessed.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

SourceId = Annotated[str, Field(pattern=r"^S\d{1,4}$")]
ShortText = Annotated[str, Field(min_length=1, max_length=600)]
LongText = Annotated[str, Field(min_length=1, max_length=3000)]

REPORT_SCHEMA_VERSION = "1.0"


class _Model(BaseModel):
    # LLM output: tolerate (and drop) unexpected keys rather than failing the whole report.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class PartyRole(StrEnum):
    COMPANY = "company"
    COMPETITOR_1 = "competitor_1"
    COMPETITOR_2 = "competitor_2"


class EvidenceCategory(StrEnum):
    HOMEPAGE = "homepage"
    PRODUCT = "product"
    FEATURES = "features"
    PRICING = "pricing"
    CUSTOMERS = "customers"
    ABOUT = "about"
    SOLUTIONS = "solutions"
    BLOG = "blog"
    OTHER = "other"
    SEARCH_RESULT = "search_result"


class Availability(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class Level(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# ----------------------------------------------------------------------------- evidence


class EvidenceItem(_Model):
    """One piece of research evidence, produced by the n8n workflow (not by the LLM)."""

    id: SourceId
    company_role: PartyRole
    company_name: Annotated[str, Field(min_length=1, max_length=200)]
    category: EvidenceCategory
    source_type: Literal["official_website", "web_search"]
    url: HttpUrl
    title: Annotated[str, Field(max_length=500)] = ""
    extracted_text: Annotated[str, Field(max_length=20000)]
    detected_prices: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list)
    retrieved_at: datetime


# ------------------------------------------------------------------------ statement types


class SourcedFact(_Model):
    statement: ShortText
    source_ids: list[SourceId] = Field(min_length=1)
    kind: Literal["fact"] = "fact"


class Interpretation(_Model):
    statement: ShortText
    reasoning: LongText | None = None
    supporting_source_ids: list[SourceId] = Field(default_factory=list)
    kind: Literal["interpretation"] = "interpretation"


# ------------------------------------------------------------------------------ profiles


class PricingPlan(_Model):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    price: Annotated[str, Field(min_length=1, max_length=120)]
    billing_period: Annotated[str, Field(max_length=60)] | None = None
    notes: Annotated[str, Field(max_length=400)] | None = None
    source_ids: list[SourceId] = Field(min_length=1)


class PricingInfo(_Model):
    status: Availability = Availability.UNAVAILABLE
    model: Annotated[str, Field(max_length=300)] | None = None
    plans: list[PricingPlan] = Field(default_factory=list, max_length=12)
    notes: Annotated[str, Field(max_length=600)] | None = None


class CompanyProfile(_Model):
    role: PartyRole
    name: Annotated[str, Field(min_length=1, max_length=200)]
    website: str | None = None
    overview: list[SourcedFact] = Field(default_factory=list, max_length=8)
    products_services: list[SourcedFact] = Field(default_factory=list, max_length=12)
    key_features: list[SourcedFact] = Field(default_factory=list, max_length=15)
    target_customers: list[SourcedFact] = Field(default_factory=list, max_length=10)
    pricing: PricingInfo = Field(default_factory=PricingInfo)
    positioning: list[SourcedFact] = Field(default_factory=list, max_length=8)
    differentiators: list[SourcedFact] = Field(default_factory=list, max_length=8)
    go_to_market: list[SourcedFact] = Field(default_factory=list, max_length=8)
    unavailable_information: list[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=15
    )


# ---------------------------------------------------------------------------- comparison


class ComparisonCell(_Model):
    value: Annotated[str, Field(min_length=1, max_length=600)]
    status: Literal["verified", "unavailable"] = "verified"
    source_ids: list[SourceId] = Field(default_factory=list)


class ComparisonRow(_Model):
    dimension: Annotated[str, Field(min_length=1, max_length=120)]
    company: ComparisonCell
    competitor_1: ComparisonCell
    competitor_2: ComparisonCell


class PartyAssessment(_Model):
    role: PartyRole
    strengths: list[Interpretation] = Field(default_factory=list, max_length=10)
    weaknesses: list[Interpretation] = Field(default_factory=list, max_length=10)


class Swot(_Model):
    strengths: list[Interpretation] = Field(default_factory=list, max_length=10)
    weaknesses: list[Interpretation] = Field(default_factory=list, max_length=10)
    opportunities: list[Interpretation] = Field(default_factory=list, max_length=10)
    threats: list[Interpretation] = Field(default_factory=list, max_length=10)


class Recommendation(_Model):
    priority: int = Field(ge=1, le=20)
    title: Annotated[str, Field(min_length=1, max_length=200)]
    description: LongText
    rationale: LongText
    impact: Level = Level.MEDIUM
    effort: Level = Level.MEDIUM
    timeframe: Annotated[str, Field(max_length=80)] | None = None
    supporting_source_ids: list[SourceId] = Field(default_factory=list)
    kind: Literal["interpretation"] = "interpretation"


class ActionItem(_Model):
    priority: int = Field(ge=1, le=30)
    action: ShortText
    owner: Annotated[str, Field(max_length=80)] | None = None
    timeframe: Annotated[str, Field(max_length=80)] | None = None
    related_recommendation: int | None = None


class ExecutiveSummary(_Model):
    summary: LongText
    key_findings: list[Interpretation] = Field(default_factory=list, max_length=8)


class CompetitiveReport(_Model):
    """The structured report returned by the LLM step and validated by the backend."""

    schema_version: str = REPORT_SCHEMA_VERSION
    executive_summary: ExecutiveSummary
    company_profile: CompanyProfile
    competitor_profiles: list[CompanyProfile] = Field(min_length=2, max_length=2)
    comparison_table: list[ComparisonRow] = Field(default_factory=list, max_length=20)
    feature_comparison: list[ComparisonRow] = Field(default_factory=list, max_length=20)
    pricing_comparison: list[ComparisonRow] = Field(default_factory=list, max_length=12)
    positioning_comparison: list[ComparisonRow] = Field(default_factory=list, max_length=12)
    similarities: list[Interpretation] = Field(default_factory=list, max_length=10)
    differences: list[Interpretation] = Field(default_factory=list, max_length=10)
    strengths_weaknesses: list[PartyAssessment] = Field(default_factory=list, max_length=3)
    swot: Swot
    market_gaps: list[Interpretation] = Field(default_factory=list, max_length=10)
    underserved_needs: list[Interpretation] = Field(default_factory=list, max_length=10)
    opportunities: list[Interpretation] = Field(default_factory=list, max_length=10)
    threats: list[Interpretation] = Field(default_factory=list, max_length=10)
    recommendations: list[Recommendation] = Field(min_length=1, max_length=12)
    action_items: list[ActionItem] = Field(default_factory=list, max_length=20)
    limitations: list[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list, max_length=15
    )

    @field_validator("recommendations")
    @classmethod
    def _sort_recommendations(cls, value: list[Recommendation]) -> list[Recommendation]:
        return sorted(value, key=lambda r: r.priority)

    @field_validator("action_items")
    @classmethod
    def _sort_actions(cls, value: list[ActionItem]) -> list[ActionItem]:
        return sorted(value, key=lambda a: a.priority)
