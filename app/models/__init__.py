"""Import every model so ``Base.metadata`` is complete (used by Alembic and tests)."""

from app.models.analysis_report import AnalysisReport
from app.models.analysis_request import AnalysisRequest
from app.models.customer import Customer
from app.models.email_connection import EmailConnection
from app.models.email_delivery import EmailDelivery
from app.models.enums import (
    AnalysisPriority,
    AnalysisStatus,
    EmailConnectionStatus,
    EmailDeliveryStatus,
    EmailProvider,
    WorkflowExecutionStatus,
)
from app.models.oauth_state import OAuthState
from app.models.workflow_execution import WorkflowExecution

__all__ = [
    "AnalysisPriority",
    "AnalysisReport",
    "AnalysisRequest",
    "AnalysisStatus",
    "Customer",
    "EmailConnection",
    "EmailConnectionStatus",
    "EmailDelivery",
    "EmailDeliveryStatus",
    "EmailProvider",
    "OAuthState",
    "WorkflowExecution",
    "WorkflowExecutionStatus",
]
