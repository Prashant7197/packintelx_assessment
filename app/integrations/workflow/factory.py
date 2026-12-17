from __future__ import annotations

from app.core.config import Settings, WorkflowBackend
from app.integrations.workflow.base import AnalysisDispatcher
from app.integrations.workflow.deferred import DeferredDispatcher
from app.integrations.workflow.n8n import N8nDispatcher


def build_dispatcher(settings: Settings) -> AnalysisDispatcher:
    match settings.workflow_backend:
        case WorkflowBackend.DEFERRED:
            return DeferredDispatcher()
        case WorkflowBackend.N8N:
            return N8nDispatcher(settings)
    raise ValueError(f"Unsupported workflow backend: {settings.workflow_backend}")
