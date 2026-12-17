"""Builds the report email. Sender comes from the caller's verified connection only."""

from __future__ import annotations

import json
import uuid

from app.integrations.email.base import Attachment, OutboundEmail
from app.models.analysis_report import AnalysisReport
from app.models.analysis_request import AnalysisRequest


def subject_for(analysis: AnalysisRequest) -> str:
    return (
        f"Competitive analysis: {analysis.company_name} vs "
        f"{analysis.competitor_1_name} and {analysis.competitor_2_name}"
    )[:300]


def compose_report_email(
    *,
    analysis: AnalysisRequest,
    report: AnalysisReport,
    sender_email: str,
    recipient_email: str,
    delivery_id: uuid.UUID,
) -> OutboundEmail:
    intro = (
        f"Hello,\n\nPlease find the competitive analysis of {analysis.company_name} versus "
        f"{analysis.competitor_1_name} and {analysis.competitor_2_name} below. Facts cite their "
        "public sources; items marked (AI interpretation) are AI-generated analysis.\n\n"
        f"Sent by {sender_email} via PackIntel.\n\n"
    )
    slug = "".join(c if c.isalnum() else "-" for c in analysis.company_name.lower()).strip("-") or "report"
    return OutboundEmail(
        sender=sender_email,
        recipient=recipient_email,
        subject=subject_for(analysis),
        text_body=intro + report.markdown_content,
        html_body=report.html_content,
        headers={
            "X-PackIntel-Analysis-Id": str(analysis.id),
            "X-PackIntel-Delivery-Id": str(delivery_id),
        },
        attachments=(
            Attachment(f"competitive-analysis-{slug}.md", report.markdown_content.encode(), "text/markdown"),
            Attachment(
                f"competitive-analysis-{slug}.json",
                json.dumps(
                    {"analysis_id": str(analysis.id), "report": report.structured_data, "sources": report.sources},
                    ensure_ascii=False, indent=2,
                ).encode(),
                "application/json",
            ),
        ),
    )
