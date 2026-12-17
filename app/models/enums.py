"""Status and type enums shared by models, schemas and services."""

from __future__ import annotations

from enum import StrEnum


class AnalysisStatus(StrEnum):
    """Lifecycle of the research + LLM analysis. Independent of email delivery."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class WorkflowExecutionStatus(StrEnum):
    """One attempt to run the n8n workflow for an analysis."""

    PENDING = "PENDING"  # record created, trigger not yet sent
    TRIGGERED = "TRIGGERED"  # n8n accepted the webhook call
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class EmailDeliveryStatus(StrEnum):
    """Delivery of a report email. ``SENT`` is only set after the provider confirms."""

    PENDING = "PENDING"
    SENDING = "SENDING"
    SENT = "SENT"
    FAILED = "FAILED"


class EmailProvider(StrEnum):
    GMAIL = "GMAIL"


class EmailConnectionStatus(StrEnum):
    PENDING = "PENDING"  # OAuth flow started, not yet completed
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"  # customer disconnected / provider revoked consent
    ERROR = "ERROR"  # token refresh failed etc.


class AnalysisPriority(StrEnum):
    PRICING = "pricing"
    FEATURES = "features"
    POSITIONING = "positioning"
    TARGET_CUSTOMERS = "target_customers"
    MARKETING = "marketing"
    STRENGTHS_WEAKNESSES = "strengths_weaknesses"
