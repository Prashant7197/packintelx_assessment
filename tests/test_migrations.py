"""Guards against drift between SQLAlchemy models and Alembic migrations (PostgreSQL only)."""

from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.base import Base

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL", "").startswith("postgresql"),
    reason="migration drift check requires PostgreSQL",
)

SCHEMA = "migration_check"


def test_single_migration_head():
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert len(script.get_heads()) == 1


async def test_migrated_schema_matches_models():
    """Run all migrations into an empty scratch schema and diff the result against the models."""
    url = os.environ["DATABASE_URL"]
    admin = create_async_engine(url)
    async with admin.begin() as conn:
        await conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        await conn.exec_driver_sql(f"CREATE SCHEMA {SCHEMA}")

    # search_path is pinned at connect time so the dialect's default schema IS the scratch
    # schema (otherwise the comparison could silently inspect `public`).
    scratch = create_async_engine(
        url, connect_args={"server_settings": {"search_path": SCHEMA}}
    )

    def _upgrade_and_diff(sync_conn):
        assert sync_conn.dialect.default_schema_name == SCHEMA
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

        tables = set(inspect(sync_conn).get_table_names(schema=SCHEMA))
        assert set(Base.metadata.tables) <= tables, tables

        ctx = MigrationContext.configure(sync_conn, opts={"compare_type": True})
        return compare_metadata(ctx, Base.metadata)

    try:
        async with scratch.begin() as conn:
            diff = await conn.run_sync(_upgrade_and_diff)
        assert diff == [], f"Models and migrations differ: {diff}"
    finally:
        await scratch.dispose()
        async with admin.begin() as conn:
            await conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        await admin.dispose()
