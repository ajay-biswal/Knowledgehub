"""Share the isolated PostgreSQL schema fixture with concurrency tests."""

from tests.integration.conftest import pg_session_factory

__all__ = ["pg_session_factory"]
