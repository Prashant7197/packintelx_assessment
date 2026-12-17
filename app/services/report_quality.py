"""Server-side grounding checks applied to every LLM report before it is stored.

The LLM is instructed to cite evidence, but the backend does not trust that blindly:

1. Citations to evidence ids that were never collected are removed.
2. ``SourcedFact`` items left with no valid citation are dropped (a fact needs a source).
3. Pricing plans with a numeric price are kept only if that number appears in the cited
   evidence text, which stops invented prices.
4. Comparison cells marked ``verified`` without a valid citation are downgraded to ``unavailable``.
5. Party identity (name/website/role) is overwritten from the stored analysis request, so a
   report can never be relabelled as being about different companies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.models.analysis_request import AnalysisRequest
from app.schemas.report import (
    Availability,
    CompanyProfile,
    ComparisonCell,
    CompetitiveReport,
    EvidenceItem,
    PartyRole,
    SourcedFact,
)

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_FACT_FIELDS = (
    "overview",
    "products_services",
    "key_features",
    "target_customers",
    "positioning",
    "differentiators",
    "go_to_market",
)
UNVERIFIED_CELL_TEXT = "Not verified in collected sources"


@dataclass(slots=True)
class QualityReport:
    dropped_facts: int = 0
    dropped_citations: int = 0
    dropped_price_plans: int = 0
    downgraded_cells: int = 0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "dropped_facts": self.dropped_facts,
            "dropped_citations": self.dropped_citations,
            "dropped_price_plans": self.dropped_price_plans,
            "downgraded_cells": self.downgraded_cells,
            "warnings": self.warnings[:50],
        }


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


class _Enforcer:
    def __init__(self, evidence: list[EvidenceItem]) -> None:
        self.evidence = {e.id: e for e in evidence}
        self.q = QualityReport()

    def ids(self, ids: list[str]) -> list[str]:
        kept = [i for i in dict.fromkeys(ids) if i in self.evidence]
        self.q.dropped_citations += len(ids) - len(kept)
        return kept

    def facts(self, facts: list[SourcedFact], where: str) -> list[SourcedFact]:
        kept = []
        for fact in facts:
            fact.source_ids = self.ids(fact.source_ids)
            if fact.source_ids:
                kept.append(fact)
            else:
                self.q.dropped_facts += 1
                self.q.warnings.append(f"Dropped uncited fact in {where}: {fact.statement[:80]}")
        return kept

    def profile(self, profile: CompanyProfile) -> None:
        for name in _FACT_FIELDS:
            setattr(profile, name, self.facts(getattr(profile, name), f"{profile.role}.{name}"))

        plans = []
        for plan in profile.pricing.plans:
            plan.source_ids = self.ids(plan.source_ids)
            numbers = _numbers(plan.price)
            cited_text = " ".join(
                self.evidence[i].extracted_text + " " + " ".join(self.evidence[i].detected_prices)
                for i in plan.source_ids
            )
            if not plan.source_ids or (numbers and not numbers & _numbers(cited_text)):
                self.q.dropped_price_plans += 1
                self.q.warnings.append(
                    f"Dropped unverifiable price for {profile.name} plan '{plan.name}' ({plan.price})"
                )
                continue
            plans.append(plan)
        had_plans = bool(profile.pricing.plans)
        profile.pricing.plans = plans
        if had_plans and not plans and profile.pricing.status == Availability.AVAILABLE:
            profile.pricing.status = Availability.UNAVAILABLE
            profile.pricing.notes = "Published pricing could not be verified from collected sources."

    def cell(self, cell: ComparisonCell) -> None:
        cell.source_ids = self.ids(cell.source_ids)
        if cell.status == "verified" and not cell.source_ids:
            cell.status = "unavailable"
            cell.value = UNVERIFIED_CELL_TEXT
            self.q.downgraded_cells += 1


def enforce_grounding(
    report: CompetitiveReport, evidence: list[EvidenceItem], analysis: AnalysisRequest
) -> QualityReport:
    """Mutates ``report`` in place and returns what was changed."""
    e = _Enforcer(evidence)

    # Authoritative identity from the stored request (never from LLM output).
    identity = {
        PartyRole.COMPANY: (analysis.company_name, analysis.company_website),
        PartyRole.COMPETITOR_1: (analysis.competitor_1_name, analysis.competitor_1_website),
        PartyRole.COMPETITOR_2: (analysis.competitor_2_name, analysis.competitor_2_website),
    }
    competitors = report.competitor_profiles
    if {p.role for p in competitors} == {PartyRole.COMPETITOR_1, PartyRole.COMPETITOR_2}:
        competitors.sort(key=lambda p: p.role.value)  # LLM listed them out of order
    profiles = [report.company_profile, *competitors]
    for profile, role in zip(
        profiles, (PartyRole.COMPANY, PartyRole.COMPETITOR_1, PartyRole.COMPETITOR_2), strict=True
    ):
        profile.role = role
        profile.name, profile.website = identity[role]
        e.profile(profile)

    for table in (
        report.comparison_table,
        report.feature_comparison,
        report.pricing_comparison,
        report.positioning_comparison,
    ):
        for row in table:
            for cell in (row.company, row.competitor_1, row.competitor_2):
                e.cell(cell)

    interpretations = [
        *report.executive_summary.key_findings,
        *report.similarities,
        *report.differences,
        *report.market_gaps,
        *report.underserved_needs,
        *report.opportunities,
        *report.threats,
        *report.swot.strengths,
        *report.swot.weaknesses,
        *report.swot.opportunities,
        *report.swot.threats,
    ]
    for assessment in report.strengths_weaknesses:
        interpretations += [*assessment.strengths, *assessment.weaknesses]
    for item in interpretations:
        item.supporting_source_ids = e.ids(item.supporting_source_ids)
    for rec in report.recommendations:
        rec.supporting_source_ids = e.ids(rec.supporting_source_ids)

    return e.q
