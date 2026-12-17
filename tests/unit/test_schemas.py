from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models.enums import AnalysisPriority
from app.schemas.analysis import AnalysisCreateRequest
from app.utils.urls import UnsafeURLError, ensure_public_http_url
from tests.conftest import analysis_payload


def test_valid_payload_normalises_fields():
    req = AnalysisCreateRequest.model_validate(
        analysis_payload(
            recipient_email="  Manager.A@Example.COM ",
            priorities=["pricing", "pricing", "features"],
        )
    )
    assert req.recipient_email == "manager.a@example.com"
    assert req.priorities == [AnalysisPriority.PRICING, AnalysisPriority.FEATURES]


def test_description_alone_is_enough():
    req = AnalysisCreateRequest.model_validate(
        analysis_payload(company={"name": "Acme", "description": "Widgets for teams"})
    )
    assert req.company.website is None


def test_company_needs_website_or_description():
    with pytest.raises(ValidationError, match="website or a short description"):
        AnalysisCreateRequest.model_validate(analysis_payload(company={"name": "Acme"}))


@pytest.mark.parametrize("count", [1, 3])
def test_exactly_two_competitors(count):
    competitors = [{"name": f"C{i}", "website": f"https://c{i}.example.com"} for i in range(count)]
    with pytest.raises(ValidationError):
        AnalysisCreateRequest.model_validate(analysis_payload(competitors=competitors))


def test_duplicate_competitor_names_rejected():
    with pytest.raises(ValidationError, match="names must all be different"):
        AnalysisCreateRequest.model_validate(
            analysis_payload(
                competitors=[
                    {"name": "Coda", "website": "https://coda.io"},
                    {"name": "coda", "website": "https://other.example.com"},
                ]
            )
        )


def test_duplicate_websites_rejected():
    with pytest.raises(ValidationError, match="websites must all be different"):
        AnalysisCreateRequest.model_validate(
            analysis_payload(
                competitors=[
                    {"name": "Coda", "website": "https://coda.io"},
                    {"name": "Notion clone", "website": "https://notion.com/x"},
                ]
            )
        )


def test_customer_id_in_payload_is_rejected():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AnalysisCreateRequest.model_validate(analysis_payload(customer_id="someone-else"))


def test_unknown_priority_rejected():
    with pytest.raises(ValidationError):
        AnalysisCreateRequest.model_validate(analysis_payload(priorities=["world_domination"]))


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080",
        "http://127.0.0.1",
        "http://10.0.0.5/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://intranet/",
        "http://printer.local/",
        "https://user:pass@example.com/",
        "ftp://example.com/",
    ],
)
def test_unsafe_urls_rejected(url):
    with pytest.raises(UnsafeURLError):
        ensure_public_http_url(url)


def test_unsafe_url_rejected_in_payload():
    with pytest.raises(ValidationError):
        AnalysisCreateRequest.model_validate(
            analysis_payload(
                competitors=[
                    {"name": "Coda", "website": "https://coda.io"},
                    {"name": "Internal", "website": "http://192.168.1.1"},
                ]
            )
        )


@pytest.mark.parametrize("url", ["https://example.com", "http://8.8.8.8/", "https://a.b.co.uk/x?y=1"])
def test_public_urls_accepted(url):
    assert ensure_public_http_url(url) == url
