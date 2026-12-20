"""Database infrastructure and transaction tests."""

from types import SimpleNamespace

import pytest
from fastapi import Request
from sqlalchemy import Integer, String, create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.core.config import Settings
from knowledgehub.infrastructure.database import NAMING_CONVENTION, Base, create_database


@pytest.mark.asyncio
async def test_session_factory_uses_explicit_defaults() -> None:
    engine, session_factory = create_database(Settings(_env_file=None))
    try:
        assert session_factory.class_ is AsyncSession
        assert session_factory.kw["expire_on_commit"] is False
        assert session_factory.kw["autoflush"] is False
        assert engine.echo is False
        assert engine.pool.size() == 5
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_request_dependency_closes_session_after_error() -> None:
    session = object()

    class SessionContext:
        exit_exception: type[BaseException] | None = None

        async def __aenter__(self):
            return session

        async def __aexit__(self, exc_type, exc_value, traceback):
            self.exit_exception = exc_type

    session_context = SessionContext()
    state = SimpleNamespace(db_session_factory=lambda: session_context)
    request = Request({"type": "http", "app": SimpleNamespace(state=state)})
    dependency = get_db_session(request)

    assert await anext(dependency) is session
    with pytest.raises(RuntimeError):
        await dependency.athrow(RuntimeError("request failed"))
    assert session_context.exit_exception is RuntimeError


def test_base_exposes_alembic_metadata_and_constraint_conventions() -> None:
    assert set(Base.metadata.tables) == {
        "users",
        "organizations",
        "organization_members",
        "workspaces",
        "workspace_members",
        "refresh_tokens",
        "documents",
        "document_versions",
        "outbox_events",
        "processed_events",
    }
    assert Base.metadata.naming_convention == NAMING_CONVENTION
    assert NAMING_CONVENTION["pk"] == "pk_%(table_name)s"
    assert NAMING_CONVENTION["fk"].startswith("fk_%(table_name)s_")


def test_explicit_transaction_rolls_back_on_failure() -> None:
    class TestBase(DeclarativeBase):
        pass

    class TransactionRecord(TestBase):
        __tablename__ = "transaction_records"

        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        value: Mapped[str] = mapped_column(String(80))

    engine = create_engine("sqlite:///:memory:")
    try:
        TestBase.metadata.create_all(engine)

        with pytest.raises(RuntimeError, match="force rollback"):
            with Session(engine) as session, session.begin():
                session.add(TransactionRecord(value="not persisted"))
                session.flush()
                raise RuntimeError("force rollback")

        with Session(engine) as session:
            count = session.scalar(select(func.count()).select_from(TransactionRecord))
        assert count == 0
    finally:
        engine.dispose()
