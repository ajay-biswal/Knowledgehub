"""API liveness route tests."""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError

from knowledgehub.api.main import create_app
from knowledgehub.core.config import Settings


@pytest.mark.asyncio
async def test_health_route_reports_api_liveness() -> None:
    app = create_app(Settings(_env_file=None))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "application": "KnowledgeHub"}


@pytest.mark.asyncio
async def test_lifespan_initializes_service_clients(monkeypatch) -> None:
    settings = Settings(_env_file=None, outbox_publisher_enabled=True)
    app = create_app(settings)
    calls = []
    publisher_started = asyncio.Event()

    class FakeKafkaProducer:
        def __init__(self, actual_settings):
            assert actual_settings is settings

        async def start(self):
            calls.append("start")

        async def close(self):
            calls.append("close")

        async def check_connection(self):
            calls.append("check")
            return True

    class FakeOutboxPublisher:
        def __init__(self, session_factory, producer, publisher_settings):
            assert session_factory is not None
            assert producer is not None
            assert publisher_settings is settings

        async def run(self, stop):
            calls.append("publisher_start")
            publisher_started.set()
            await stop.wait()
            calls.append("publisher_stop")

    monkeypatch.setattr("knowledgehub.api.main.KafkaProducer", FakeKafkaProducer)
    monkeypatch.setattr("knowledgehub.api.main.OutboxPublisher", FakeOutboxPublisher)

    async with app.router.lifespan_context(app):
        await publisher_started.wait()
        assert app.state.settings is settings
        assert app.state.db_session_factory is not None
        assert app.state.redis is not None
        assert app.state.qdrant is not None
        assert app.state.kafka_producer is not None
        assert calls == ["start", "publisher_start"]
    assert calls == ["start", "publisher_start", "publisher_stop", "close"]


@pytest.mark.asyncio
async def test_kafka_readiness_checks_metadata_without_publishing() -> None:
    app = create_app(Settings(_env_file=None))

    class MetadataProbe:
        def __init__(self) -> None:
            self.calls = 0

        async def check_connection(self) -> bool:
            self.calls += 1
            return True

    probe = MetadataProbe()
    app.state.kafka_producer = probe
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/ready/kafka")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert probe.calls == 1


@pytest.mark.asyncio
async def test_readiness_can_check_a_disposable_database() -> None:
    settings = Settings(_env_file=None, database_readiness_check=True)
    app = create_app(settings)

    class ConnectionContext:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return None

        async def execute(self, statement):
            assert str(statement) == "SELECT 1"

    engine = type("FakeEngine", (), {"connect": lambda self: ConnectionContext()})()
    app.state.settings = settings
    app.state.db_engine = engine

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


@pytest.mark.asyncio
async def test_readiness_hides_database_errors() -> None:
    settings = Settings(_env_file=None, database_readiness_check=True)
    app = create_app(settings)

    class FailingConnectionContext:
        async def __aenter__(self):
            raise SQLAlchemyError("password=private-value")

        async def __aexit__(self, exc_type, exc_value, traceback):
            return None

    engine = type(
        "FailingEngine",
        (),
        {"connect": lambda self: FailingConnectionContext()},
    )()
    app.state.settings = settings
    app.state.db_engine = engine

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "not_ready"}
    assert "private-value" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:5173"])
async def test_auth_preflight_allows_local_frontend_origin(origin: str) -> None:
    app = create_app(Settings(_env_file=None))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.options(
            "/api/v1/auth/register",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "POST" in response.headers["access-control-allow-methods"]
