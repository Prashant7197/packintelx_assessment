from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.models.analysis_request import AnalysisRequest
from app.schemas.report import CompetitiveReport, EvidenceItem
from app.services.report_quality import UNVERIFIED_CELL_TEXT, enforce_grounding
from app.services.report_renderer import render_report
from tests import factories


def _analysis() -> AnalysisRequest:
    return AnalysisRequest(
        company_name="Notion", company_website="https://www.notion.com/",
        competitor_1_name="Coda", competitor_1_website="https://coda.io/",
        competitor_2_name="Confluence", competitor_2_website="https://www.atlassian.com/software/confluence",
    )


def _parse(data: dict) -> tuple[CompetitiveReport, list[EvidenceItem]]:
    return CompetitiveReport.model_validate(data), [EvidenceItem.model_validate(e) for e in factories.evidence()]


def test_valid_report_passes_unchanged():
    report, ev = _parse(factories.report())
    q = enforce_grounding(report, ev, _analysis())
    assert q.dropped_facts == q.dropped_price_plans == q.downgraded_cells == 0
    assert [r.priority for r in report.recommendations] == [1, 2]  # sorted by priority


def test_report_requires_two_competitors_and_a_recommendation():
    data = factories.report()
    data["competitor_profiles"] = data["competitor_profiles"][:1]
    with pytest.raises(ValidationError):
        CompetitiveReport.model_validate(data)
    data = factories.report()
    data["recommendations"] = []
    with pytest.raises(ValidationError):
        CompetitiveReport.model_validate(data)


def test_fact_without_citation_is_rejected_by_schema():
    data = factories.report()
    data["company_profile"]["overview"] = [{"statement": "Uncited claim", "source_ids": []}]
    with pytest.raises(ValidationError):
        CompetitiveReport.model_validate(data)


def test_hallucinated_citations_are_removed_and_fact_dropped():
    data = factories.report()
    data["company_profile"]["overview"].append({"statement": "Has 100M users.", "source_ids": ["S99"]})
    data["company_profile"]["key_features"] = [{"statement": "AI assistant.", "source_ids": ["S1", "S77"]}]
    report, ev = _parse(data)
    q = enforce_grounding(report, ev, _analysis())
    statements = [f.statement for f in report.company_profile.overview]
    assert "Has 100M users." not in statements
    assert report.company_profile.key_features[0].source_ids == ["S1"]
    assert q.dropped_facts == 1 and q.dropped_citations == 2


def test_invented_price_is_dropped():
    data = factories.report()
    data["company_profile"]["pricing"]["plans"].append(
        {"name": "Business", "price": "$25 per seat/month", "source_ids": ["S2"]}  # $25 not in S2
    )
    report, ev = _parse(data)
    q = enforce_grounding(report, ev, _analysis())
    assert [p.name for p in report.company_profile.pricing.plans] == ["Plus"]
    assert q.dropped_price_plans == 1
    assert any("Business" in w for w in q.warnings)


def test_all_prices_invented_marks_pricing_unavailable():
    data = factories.report()
    data["company_profile"]["pricing"]["plans"] = [{"name": "Pro", "price": "$99", "source_ids": ["S1"]}]
    report, ev = _parse(data)
    enforce_grounding(report, ev, _analysis())
    assert report.company_profile.pricing.status == "unavailable"
    assert report.company_profile.pricing.plans == []


def test_verified_cell_without_valid_source_is_downgraded():
    data = factories.report()
    data["comparison_table"][0]["competitor_1"] = {"value": "50k customers", "status": "verified", "source_ids": ["S42"]}
    report, ev = _parse(data)
    q = enforce_grounding(report, ev, _analysis())
    cell = report.comparison_table[0].competitor_1
    assert cell.status == "unavailable" and cell.value == UNVERIFIED_CELL_TEXT
    assert q.downgraded_cells == 1


def test_identity_is_taken_from_the_analysis_not_the_llm():
    data = factories.report()
    data["company_profile"]["name"] = "Totally Different Corp"
    data["competitor_profiles"].reverse()  # LLM listed competitors out of order
    report, ev = _parse(data)
    enforce_grounding(report, ev, _analysis())
    assert report.company_profile.name == "Notion"
    assert [p.name for p in report.competitor_profiles] == ["Coda", "Confluence"]
    assert report.competitor_profiles[0].overview[0].source_ids == ["S3"]  # content followed the role


def test_render_contains_all_sections_sources_and_labels():
    report, ev = _parse(factories.report())
    enforce_grounding(report, ev, _analysis())
    out = render_report(report, ev, generated_at=datetime(2026, 12, 17, tzinfo=UTC), llm_label="google-gemini/x")
    md = out.markdown
    for heading in (
        "Executive summary", "Company profile", "Competitor profiles", "Competitive comparison",
        "Product & feature comparison", "Pricing comparison", "Positioning & USP comparison",
        "Strengths & weaknesses", "SWOT analysis", "Market opportunities", "Threats",
        "Prioritised recommendations", "Sources & references",
    ):
        assert heading in md, heading
    assert "[S2](https://www.notion.com/pricing)" in md
    assert "_(AI interpretation)_" in md
    assert md.index("P1. First") < md.index("P2. Second")
    assert '<a href="https://coda.io/"' in out.html


def test_html_escapes_untrusted_content():
    data = factories.report()
    data["executive_summary"]["summary"] = "<script>alert(1)</script> & co"
    report, ev = _parse(data)
    out = render_report(report, ev, generated_at=datetime(2026, 12, 17, tzinfo=UTC), llm_label="x")
    assert "<script>" not in out.html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in out.html


def test_mock_llm_output_conforms_to_schema_and_grounding():
    from tools.mock_llm.server import build_report

    ev = factories.evidence()
    prompt_evidence = [{**e, "text": e["extracted_text"]} for e in ev]
    request = {
        "company": {"name": "Notion", "website": "https://www.notion.com/"},
        "competitors": [{"name": "Coda", "website": "https://coda.io/"},
                        {"name": "Confluence", "website": "https://www.atlassian.com/"}],
    }
    report = CompetitiveReport.model_validate(build_report(request, prompt_evidence))
    q = enforce_grounding(report, [EvidenceItem.model_validate(e) for e in ev], _analysis())
    assert q.dropped_facts == 0 and q.dropped_price_plans == 0
    assert report.company_profile.pricing.plans[0].price == "$10 per seat/month"
