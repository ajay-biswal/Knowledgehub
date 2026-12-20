"""Settings validation tests."""

import pytest
from pydantic import ValidationError

from knowledgehub.api.main import create_app
from knowledgehub.core.config import Settings, get_settings


def test_settings_have_typed_local_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_name == "KnowledgeHub"
    assert settings.debug is False
    assert str(settings.database_url).startswith("postgresql+asyncpg://")
    assert str(settings.redis_url).startswith("redis://")
    assert str(settings.qdrant_url).startswith("http://")
    assert settings.kafka_bootstrap_servers == "127.0.0.1:9092"
    assert settings.kafka_client_id == "knowledgehub-api"
    assert settings.kafka_producer_acks == "all"
    assert settings.kafka_request_timeout_ms == 10_000
    assert settings.kafka_delivery_timeout_ms == 30_000


def test_settings_read_environment_values(monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://reader:example@localhost:5432/knowledgehub",
    )
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6380/1")
    monkeypatch.setenv("QDRANT_URL", "https://qdrant.example.test")
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("DATABASE_ECHO", "true")
    monkeypatch.setenv("DATABASE_POOL_SIZE", "8")
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:29092,broker:29092")
    monkeypatch.setenv("KAFKA_CLIENT_ID", "knowledgehub-test")
    monkeypatch.setenv("KAFKA_PRODUCER_ACKS", "1")
    monkeypatch.setenv("KAFKA_REQUEST_TIMEOUT_MS", "12000")
    monkeypatch.setenv("KAFKA_DELIVERY_TIMEOUT_MS", "35000")

    settings = Settings(_env_file=None)

    assert settings.debug is True
    assert settings.database_echo is True
    assert settings.database_pool_size == 8
    assert str(settings.database_url).endswith("/knowledgehub")
    assert str(settings.redis_url) == "redis://localhost:6380/1"
    assert str(settings.qdrant_url) == "https://qdrant.example.test/"
    assert settings.kafka_bootstrap_servers == "kafka:29092,broker:29092"
    assert settings.kafka_client_id == "knowledgehub-test"
    assert settings.kafka_producer_acks == "1"
    assert settings.kafka_request_timeout_ms == 12_000
    assert settings.kafka_delivery_timeout_ms == 35_000


def test_outbox_lease_must_exceed_kafka_delivery_timeout() -> None:
    with pytest.raises(ValidationError, match="outbox_lease_seconds"):
        Settings(_env_file=None, kafka_delivery_timeout_ms=60_000, outbox_lease_seconds=60)


def test_create_app_injects_explicit_settings_into_request_dependencies() -> None:
    settings = Settings(_env_file=None, jwt_signing_key="unit-test-signing-key-at-least-32-bytes")
    application = create_app(settings)

    assert application.dependency_overrides[get_settings]() is settings
