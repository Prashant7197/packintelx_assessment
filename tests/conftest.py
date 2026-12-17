"""Test configuration.

Tests use ``TEST_DATABASE_URL`` (e.g. a dedicated Postgres database) when set, otherwise a
temporary SQLite file. Environment variables are set *before* importing the app so that
settings never point at the development database.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="packintel-tests-"))
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite+aiosqlite:///{(_TMP_DIR / 'test.db').as_posix()}"
)
os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-that-is-definitely-long-enough-0123456789"
os.environ["WORKFLOW_BACKEND"] = "deferred"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["N8N_WEBHOOK_URL"] = "http://n8n.test/webhook/competitive-analysis"
os.environ["PACKINTEL_WORKFLOW_SECRET"] = "test-workflow-secret-0123456789-abcdefghijklmnop"
os.environ["WATCHDOG_ENABLED"] = "false"
os.environ["N8N_RETRY_BACKOFF_SECONDS"] = "0"
# Gmail OAuth points at the in-process MOCK Google app (tools/mock_google); no real Google calls.
os.environ["GOOGLE_OAUTH_CLIENT_ID"] = "mock-client-id.apps.googleusercontent.com"
os.environ["GOOGLE_OAUTH_CLIENT_SECRET"] = "mock-client-secret"
os.environ["GOOGLE_OAUTH_REDIRECT_URI"] = "http://localhost:8000/api/v1/email-connections/gmail/callback"
os.environ["GOOGLE_OAUTH_AUTHORIZE_URL"] = "http://google.test/o/oauth2/v2/auth"
os.environ["GOOGLE_OAUTH_TOKEN_URL"] = "http://google.test/token"
os.environ["GOOGLE_OAUTH_REVOKE_URL"] = "http://google.test/revoke"
os.environ["GOOGLE_USERINFO_URL"] = "http://google.test/v1/userinfo"
os.environ["GMAIL_API_BASE_URL"] = "http://google.test"
os.environ["CREDENTIALS_ENCRYPTION_KEY"] = "8m3xQ0r9d8oS2nZbE7cQ4m1f9WlK3yR6tU5vA2bC0dE="

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import delete  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.main import create_app  # noqa: E402

API = "/api/v1"
DEFAULT_PASSWORD = "CorrectHorse42!"


@pytest.fixture
def tmp_path() -> Path:
    """Per-test scratch dir under the suite's temp dir (avoids pytest's shared basetemp)."""
    return Path(tempfile.mkdtemp(prefix="t-", dir=_TMP_DIR))


@pytest.fixture(scope="session")
async def engine():
    engine = init_engine(get_settings())
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await dispose_engine()


@pytest.fixture(autouse=True)
async def _clean_tables(engine) -> AsyncIterator[None]:
    yield
    async with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(delete(table))


@pytest.fixture
async def db_session(engine) -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


@pytest.fixture(scope="session")
def app(engine):
    return create_app(get_settings())


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


RegisterFn = Callable[..., Awaitable[dict]]


@pytest.fixture
def register_and_login(client: httpx.AsyncClient) -> RegisterFn:
    """Register a customer and return {"id", "email", "token", "headers"}."""

    async def _do(email: str | None = None, password: str = DEFAULT_PASSWORD) -> dict:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        r = await client.post(
            f"{API}/auth/register",
            json={"email": email, "password": password, "full_name": "Test User"},
        )
        assert r.status_code == 201, r.text
        r = await client.post(f"{API}/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
        me = await _me(client, token)
        return {
            "id": me["id"],
            "email": email,
            "token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }

    return _do


async def _me(client: httpx.AsyncClient, token: str) -> dict:
    r = await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
async def customer_a(register_and_login: RegisterFn) -> dict:
    return await register_and_login("customer.a@example.com")


@pytest.fixture
async def customer_b(register_and_login: RegisterFn) -> dict:
    return await register_and_login("customer.b@example.com")


def analysis_payload(**overrides) -> dict:
    payload = {
        "company": {
            "name": "Notion",
            "website": "https://www.notion.com",
            "description": "All-in-one workspace.",
        },
        "competitors": [
            {"name": "Coda", "website": "https://coda.io"},
            {"name": "Confluence", "website": "https://www.atlassian.com/software/confluence"},
        ],
        "priorities": ["pricing", "features"],
        "recipient_email": "manager.a@example.com",
    }
    payload.update(overrides)
    return payload
