"""Typed application settings loaded when the application starts."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    AnyHttpUrl,
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from knowledgehub.events.topics import DEFAULT_CONSUMER_TOPICS


class Settings(BaseSettings):
    """Runtime configuration, with safe defaults for local development."""

    app_name: str = "KnowledgeHub"
    app_version: str = "0.1.0"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    database_url: PostgresDsn = Field(
        default="postgresql+asyncpg://knowledgehub:knowledgehub@127.0.0.1:5436/knowledgehub",
        validate_default=True,
        repr=False,
    )
    database_echo: bool = False
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout_seconds: int = Field(default=30, ge=1)
    database_pool_recycle_seconds: int = Field(default=1800, ge=1)
    database_readiness_check: bool = False
    jwt_signing_key: SecretStr | None = Field(default=None, repr=False)
    jwt_issuer: str = "knowledgehub"
    jwt_audience: str = "knowledgehub-api"
    auth_cookie_secure: bool = True
    redis_url: RedisDsn = Field(
        default="redis://127.0.0.1:6379/0",
        validate_default=True,
        repr=False,
    )
    qdrant_url: AnyHttpUrl = Field(
        default="http://127.0.0.1:6333",
        validate_default=True,
        repr=False,
    )
    document_storage_root: Path = Field(default=Path("var/knowledgehub/documents"), repr=False)
    document_max_upload_size_bytes: int = Field(default=25 * 1024 * 1024, ge=1)
    document_max_extraction_size_bytes: int = Field(default=25 * 1024 * 1024, ge=1)
    document_max_docx_uncompressed_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
    kafka_bootstrap_servers: str = Field(default="127.0.0.1:9092", min_length=1)
    kafka_client_id: str = Field(default="knowledgehub-api", min_length=1, max_length=255)
    kafka_producer_acks: Literal["all", "1"] = "all"
    kafka_request_timeout_ms: int = Field(default=10_000, ge=1_000, le=120_000)
    kafka_delivery_timeout_ms: int = Field(default=30_000, ge=1_000, le=120_000)
    kafka_consumer_group_id: str = Field(
        default="knowledgehub-event-inbox", min_length=1, max_length=255
    )
    kafka_consumer_topics: str = ",".join(DEFAULT_CONSUMER_TOPICS)
    kafka_consumer_poll_timeout_ms: int = Field(default=1_000, ge=1, le=30_000)
    kafka_consumer_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_publisher_enabled: bool = True
    outbox_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0, le=300)
    outbox_lease_seconds: int = Field(default=60, ge=5, le=3600)
    outbox_max_attempts: int = Field(default=8, ge=1, le=100)
    outbox_retry_base_seconds: float = Field(default=1.0, gt=0, le=3600)
    outbox_retry_max_seconds: float = Field(default=300.0, gt=0, le=86400)
    outbox_retry_jitter_ratio: float = Field(default=0.2, ge=0, le=1)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        validate_default=True,
    )

    @field_validator("kafka_consumer_topics")
    @classmethod
    def validate_consumer_topics(cls, value: str) -> str:
        topics = [topic.strip() for topic in value.split(",")]
        if not topics or any(not topic for topic in topics):
            raise ValueError("kafka_consumer_topics must contain comma-separated topic names")
        if len(set(topics)) != len(topics):
            raise ValueError("kafka_consumer_topics must not contain duplicates")
        return ",".join(topics)

    @property
    def consumer_topics(self) -> tuple[str, ...]:
        return tuple(self.kafka_consumer_topics.split(","))

    @model_validator(mode="after")
    def lease_exceeds_delivery_timeout(self) -> Self:
        """Prevent a normal Kafka send from outliving its database claim lease."""
        if self.outbox_lease_seconds * 1000 <= self.kafka_delivery_timeout_ms:
            raise ValueError("outbox_lease_seconds must exceed kafka_delivery_timeout_ms")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings on demand and cache them for the process lifetime."""
    return Settings()
