from fastapi import APIRouter

from app.api.v1.routes import analyses, auth, email_connections, health, workflows

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(analyses.router)
api_router.include_router(email_connections.router)
api_router.include_router(workflows.router)
