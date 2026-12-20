"""Application-level asynchronous Kafka producer adapter."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

from aiokafka import AIOKafkaProducer  # type: ignore[import-untyped]
from aiokafka.structs import RecordMetadata  # type: ignore[import-untyped]

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import KnowledgeHubEvent, serialize_event
from knowledgehub.events.topics import partition_key_for, topic_for

logger = logging.getLogger(__name__)
type KafkaMessageKey = str | bytes | None


class KafkaProducerNotStartedError(RuntimeError):
    """Raised when the producer is used outside its application lifespan."""


class KafkaStartupError(RuntimeError):
    """Raised when a producer cannot connect during application startup."""


class KafkaMessageSerializationError(ValueError):
    """Raised when a message cannot be encoded as JSON."""


class KafkaDeliveryError(RuntimeError):
    """Raised when a message's broker acknowledgement cannot be confirmed."""


@dataclass(frozen=True, slots=True)
class KafkaDeliveryReceipt:
    topic: str
    partition: int
    offset: int


class KafkaProducer:
    """One process-scoped, JSON-serializing aiokafka producer."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._producer: AIOKafkaProducer | None = None
        self._lifecycle_lock = asyncio.Lock()

    @property
    def is_started(self) -> bool:
        return self._producer is not None

    async def start(self) -> None:
        """Connect once; startup errors fail application startup clearly."""
        async with self._lifecycle_lock:
            if self._producer is not None:
                return
            acknowledgements: str | int = (
                "all" if self._settings.kafka_producer_acks == "all" else 1
            )
            producer = AIOKafkaProducer(
                bootstrap_servers=self._settings.kafka_bootstrap_servers,
                client_id=self._settings.kafka_client_id,
                acks=acknowledgements,
                request_timeout_ms=self._settings.kafka_request_timeout_ms,
            )
            try:
                await producer.start()
            except BaseException as exc:
                try:
                    await asyncio.shield(producer.stop())
                except BaseException as stop_exc:
                    logger.warning(
                        "kafka.producer.cleanup_after_start_failure",
                        extra={"error_type": type(stop_exc).__name__},
                    )
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise KafkaStartupError("Kafka producer failed to start") from exc
            self._producer = producer

    async def close(self) -> None:
        """Flush pending sends and release producer resources during shutdown."""
        async with self._lifecycle_lock:
            producer = self._producer
            self._producer = None
            if producer is not None:
                await producer.stop()

    async def send_json(
        self,
        topic: str,
        message: object,
        *,
        key: KafkaMessageKey = None,
    ) -> KafkaDeliveryReceipt:
        """Serialize and publish one JSON message, waiting for broker acknowledgement."""
        producer = self._producer
        if producer is None:
            raise KafkaProducerNotStartedError("Kafka producer is not started")
        try:
            value = json.dumps(
                message,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise KafkaMessageSerializationError("Message is not JSON serializable") from exc

        encoded_key = key.encode("utf-8") if isinstance(key, str) else key
        return await self._send_serialized(topic, value, encoded_key)

    async def send_event(self, event: KnowledgeHubEvent) -> KafkaDeliveryReceipt:
        """Publish a typed event to its centralized topic with document ordering key."""
        return await self._send_serialized(
            topic_for(event).value,
            serialize_event(event),
            partition_key_for(event).encode("utf-8"),
        )

    async def _send_serialized(
        self,
        topic: str,
        value: bytes,
        key: bytes | None,
    ) -> KafkaDeliveryReceipt:
        producer = self._producer
        if producer is None:
            raise KafkaProducerNotStartedError("Kafka producer is not started")
        try:
            metadata: RecordMetadata = await asyncio.wait_for(
                producer.send_and_wait(topic, value=value, key=key),
                timeout=self._settings.kafka_delivery_timeout_ms / 1000,
            )
        except TimeoutError as exc:
            raise KafkaDeliveryError(
                "Kafka delivery acknowledgement timed out; delivery outcome may be unknown"
            ) from exc
        except Exception as exc:
            raise KafkaDeliveryError("Kafka message delivery was not acknowledged") from exc
        return KafkaDeliveryReceipt(
            topic=metadata.topic,
            partition=metadata.partition,
            offset=metadata.offset,
        )

    async def check_connection(self) -> bool:
        """Request cluster metadata without producing a message."""
        producer = self._producer
        if producer is None:
            return False
        try:
            await producer.client.fetch_all_metadata()
        except Exception as exc:
            logger.warning(
                "kafka.connectivity_check.failed",
                extra={"error_type": type(exc).__name__},
            )
            return False
        return True
