"""Dependency wiring: builds controllers/services per request (composition root for the API)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.controllers.analysis_controller import AnalysisController
from app.controllers.auth_controller import AuthController
from app.controllers.email_controller import EmailController
from app.controllers.workflow_controller import WorkflowController
from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.integrations.email.base import EmailSender
from app.integrations.email.gmail import GmailSender
from app.integrations.google.oauth import GoogleOAuthClient
from app.integrations.workflow.base import AnalysisDispatcher
from app.integrations.workflow.factory import build_dispatcher
from app.services.analysis_service import AnalysisService
from app.services.auth_service import AuthService
from app.services.email_connection_service import EmailConnectionService
from app.services.email_delivery_service import EmailDeliveryService
from app.services.workflow_service import WorkflowService

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_dispatcher(settings: SettingsDep) -> AnalysisDispatcher:
    return build_dispatcher(settings)


def get_google_oauth_client(settings: SettingsDep) -> GoogleOAuthClient | None:
    """None when Gmail is not configured (endpoints then answer 503 gmail_not_configured)."""
    return GoogleOAuthClient(settings) if settings.gmail_enabled else None


def get_email_sender(settings: SettingsDep) -> EmailSender | None:
    return GmailSender(settings) if settings.gmail_enabled else None


def get_email_controller(
    session: SessionDep,
    settings: SettingsDep,
    oauth: Annotated[GoogleOAuthClient | None, Depends(get_google_oauth_client)],
    sender: Annotated[EmailSender | None, Depends(get_email_sender)],
) -> EmailController:
    connections = EmailConnectionService(session, settings, oauth)
    return EmailController(settings, connections, EmailDeliveryService(session, settings, connections, sender))


def get_auth_controller(session: SessionDep, settings: SettingsDep) -> AuthController:
    return AuthController(AuthService(session, settings))


def get_analysis_controller(session: SessionDep, settings: SettingsDep) -> AnalysisController:
    return AnalysisController(AnalysisService(session), settings)


def get_workflow_controller(session: SessionDep, settings: SettingsDep) -> WorkflowController:
    return WorkflowController(WorkflowService(session, settings), settings)


AuthControllerDep = Annotated[AuthController, Depends(get_auth_controller)]
AnalysisControllerDep = Annotated[AnalysisController, Depends(get_analysis_controller)]
WorkflowControllerDep = Annotated[WorkflowController, Depends(get_workflow_controller)]
EmailControllerDep = Annotated[EmailController, Depends(get_email_controller)]
DispatcherDep = Annotated[AnalysisDispatcher, Depends(get_dispatcher)]
