"""PostgreSQL-only integration fixtures using an isolated temporary schema."""

from collections.abc import AsyncIterator
from os import environ
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.api.main import create_app
from knowledgehub.core.config import Settings

TEST_KEY = "integration-test-signing-key-at-least-32-bytes-long"


def _test_url() -> str:
    url = environ.get("KNOWLEDGEHUB_TEST_DATABASE_URL", "")
    if not url:
        pytest.fail(
            "Set KNOWLEDGEHUB_TEST_DATABASE_URL to a dedicated disposable PostgreSQL database "
            "before running integration tests."
        )
    parsed = make_url(url)
    if parsed.drivername != "postgresql+asyncpg":
        pytest.fail("KNOWLEDGEHUB_TEST_DATABASE_URL must use the postgresql+asyncpg driver.")
    if parsed.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail(
            "Integration tests only allow loopback PostgreSQL hosts; "
            "remote database hosts are denied."
        )
    if parsed.port != 5437:
        pytest.fail(
            "KNOWLEDGEHUB_TEST_DATABASE_URL must use the dedicated PostgreSQL test port 5437."
        )
    if not parsed.database or not parsed.database.endswith("_test"):
        pytest.fail(
            "KNOWLEDGEHUB_TEST_DATABASE_URL must use a database name ending exactly in '_test'."
        )
    return url


@pytest_asyncio.fixture(scope="session")
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Create/drop only a fresh schema in an explicitly named disposable test database."""
    url = _test_url()
    schema = f"kh_it_{uuid4().hex}"
    admin_engine = create_async_engine(url, pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(CreateSchema(schema))

    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": f"{schema},public"}},
    )
    try:
        async with engine.begin() as connection:

            def upgrade(sync_connection) -> None:
                alembic_config = Config("alembic.ini")
                alembic_config.attributes["connection"] = sync_connection
                command.upgrade(alembic_config, "head")

            await connection.run_sync(upgrade)
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            if revision != "8d6acb9f2e41":
                pytest.fail(f"Disposable integration schema migration ended at {revision!r}.")
        yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    finally:
        await engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(DropSchema(schema, cascade=True))
        await admin_engine.dispose()


@pytest.fixture
def http_client(pg_session_factory: async_sessionmaker[AsyncSession], tmp_path) -> TestClient:
    """Build an actual HTTP client whose requests use the isolated schema."""
    settings = Settings(
        _env_file=None,
        database_url=_test_url(),
        jwt_signing_key=TEST_KEY,
        auth_cookie_secure=False,
        document_storage_root=tmp_path / "documents",
        document_max_upload_size_bytes=1024,
        outbox_publisher_enabled=False,
    )
    app = create_app(settings)

    async def session_override() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    with TestClient(app) as client:
        yield client


async def set_inactive_user(factory: async_sessionmaker[AsyncSession], user_id) -> None:
    async with factory() as session:
        await session.execute(
            text("UPDATE users SET is_active = false WHERE id = :user_id"), {"user_id": user_id}
        )
        await session.commit()


async def set_inactive_organization(
    factory: async_sessionmaker[AsyncSession], organization_id
) -> None:
    async with factory() as session:
        await session.execute(
            text("UPDATE organizations SET is_active = false WHERE id = :org_id"),
            {"org_id": organization_id},
        )
        await session.commit()
