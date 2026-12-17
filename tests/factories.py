"""Builders for realistic workflow evidence and LLM reports used across tests."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.integrations.workflow.signing import sign


def evidence(company: str = "Notion", c1: str = "Coda", c2: str = "Confluence") -> list[dict]:
    return [
        {
            "id": "S1", "company_role": "company", "company_name": company, "category": "homepage",
            "source_type": "official_website", "url": "https://www.notion.com/",
            "title": f"{company} – connected workspace",
            "extracted_text": f"{company} is the connected workspace where better, faster work happens.",
            "detected_prices": [], "retrieved_at": "2026-12-17T10:00:00Z",
        },
        {
            "id": "S2", "company_role": "company", "company_name": company, "category": "pricing",
            "source_type": "official_website", "url": "https://www.notion.com/pricing",
            "title": f"{company} pricing",
            "extracted_text": "Free for individuals. Plus $10 per seat/month billed annually.",
            "detected_prices": ["$10 per seat/month"], "retrieved_at": "2026-12-17T10:00:05Z",
        },
        {
            "id": "S3", "company_role": "competitor_1", "company_name": c1, "category": "homepage",
            "source_type": "official_website", "url": "https://coda.io/",
            "title": f"{c1}", "extracted_text": f"{c1} brings teams and tools together in one doc.",
            "detected_prices": [], "retrieved_at": "2026-12-17T10:00:10Z",
        },
        {
            "id": "S4", "company_role": "competitor_2", "company_name": c2, "category": "features",
            "source_type": "official_website", "url": "https://www.atlassian.com/software/confluence/features",
            "title": f"{c2} features", "extracted_text": f"{c2} offers pages, whiteboards and databases.",
            "detected_prices": [], "retrieved_at": "2026-12-17T10:00:15Z",
        },
    ]


def _interp(text: str, ids: list[str] | None = None) -> dict:
    return {"statement": text, "reasoning": "Because of the evidence.", "supporting_source_ids": ids or []}


def _profile(role: str, name: str, facts: dict[str, list[dict]] | None = None, pricing: dict | None = None) -> dict:
    base = {
        "role": role, "name": name, "website": None, "overview": [], "products_services": [],
        "key_features": [], "target_customers": [], "positioning": [], "differentiators": [],
        "go_to_market": [], "unavailable_information": [],
        "pricing": pricing or {"status": "unavailable", "plans": []},
    }
    base.update(facts or {})
    return base


def _cell(value: str, ids: list[str]) -> dict:
    return {"value": value, "status": "verified" if ids else "unavailable", "source_ids": ids}


def report(company: str = "Notion", c1: str = "Coda", c2: str = "Confluence") -> dict:
    return {
        "schema_version": "1.0",
        "executive_summary": {
            "summary": f"{company} competes on breadth against {c1} and {c2}.",
            "key_findings": [_interp("Pricing transparency is a differentiator.", ["S2"])],
        },
        "company_profile": _profile(
            "company", company,
            {"overview": [{"statement": f"{company} is a connected workspace.", "source_ids": ["S1"]}]},
            {"status": "available", "model": "Per seat",
             "plans": [{"name": "Plus", "price": "$10 per seat/month", "billing_period": "annual", "source_ids": ["S2"]}]},
        ),
        "competitor_profiles": [
            _profile("competitor_1", c1,
                     {"overview": [{"statement": f"{c1} combines docs and tools.", "source_ids": ["S3"]}]}),
            _profile("competitor_2", c2,
                     {"key_features": [{"statement": "Pages, whiteboards and databases.", "source_ids": ["S4"]}]}),
        ],
        "comparison_table": [
            {"dimension": "Core offering", "company": _cell("Connected workspace", ["S1"]),
             "competitor_1": _cell("Doc + tools", ["S3"]), "competitor_2": _cell("Wiki", ["S4"])},
        ],
        "feature_comparison": [],
        "pricing_comparison": [
            {"dimension": "Entry paid plan", "company": _cell("$10 per seat/month", ["S2"]),
             "competitor_1": _cell("Not publicly available", []), "competitor_2": _cell("Not publicly available", [])},
        ],
        "positioning_comparison": [],
        "similarities": [_interp("All target knowledge workers.")],
        "differences": [_interp("Different depth of database features.", ["S4"])],
        "strengths_weaknesses": [
            {"role": "company", "strengths": [_interp("Transparent pricing.", ["S2"])], "weaknesses": []},
        ],
        "swot": {
            "strengths": [_interp("Brand.")], "weaknesses": [_interp("Enterprise depth.")],
            "opportunities": [_interp("AI features.")], "threats": [_interp("Bundling by suites.")],
        },
        "market_gaps": [_interp("Mid-market migration tooling.")],
        "underserved_needs": [_interp("Offline-first teams.")],
        "opportunities": [_interp("Templates for regulated industries.")],
        "threats": [_interp("Suite bundling.")],
        "recommendations": [
            {"priority": 2, "title": "Second", "description": "Do the second thing.", "rationale": "Reason 2.",
             "impact": "medium", "effort": "low"},
            {"priority": 1, "title": "First", "description": "Do the first thing.", "rationale": "Reason 1.",
             "impact": "high", "effort": "medium", "supporting_source_ids": ["S2"]},
        ],
        "action_items": [{"priority": 1, "action": "Ship pricing comparison page", "owner": "Marketing"}],
        "limitations": ["Public sources only."],
    }


def callback_payload(
    analysis_id: str | uuid.UUID,
    execution_id: str | uuid.UUID,
    *,
    status: str = "completed",
    report_data: dict | None | Any = ...,
    evidence_data: list[dict] | None = None,
    error: dict | None = None,
) -> dict:
    payload: dict[str, Any] = {
        "analysis_id": str(analysis_id),
        "execution_id": str(execution_id),
        "n8n_execution_id": "42",
        "status": status,
        "report": report() if report_data is ... else report_data,
        "evidence": evidence() if evidence_data is None else evidence_data,
        "research_summary": {"evidence_count": 4},
        "llm": {"provider": "google-gemini", "model": "gemini-test"},
        "error": error,
    }
    if status == "failed":
        payload["report"] = None
    return payload


def signed(payload: dict, secret: str, *, now: int | None = None) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload).encode()
    return body, {"Content-Type": "application/json", **sign(secret, "callback", body, now=now)}
