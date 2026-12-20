"""Asynchronous aiokafka consumer adapter with explicit offset commits."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Protocol

from aiokafka import AIOKafkaConsumer  # type: ignore[import-untyped]
from aiokafka.abc import ConsumerRebalanceListener  # type: ignore[import-untyped]
from aiokafka.structs import ConsumerRecord, TopicPartition  # type: ignore[import-untyped]

from knowledgehub.core.config import Settings

logger = logging.getLogger(__name__)


class ConsumerClient(Protocol):
    def subscribe(
        self, topics: list[str], listener: ConsumerRebalanceListener | None = None
    ) -> None: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def getmany(
        self, *, timeout_ms: int, max_records: int | None = None
    ) -> Mapping[TopicPartition, list[ConsumerRecord]]: ...

    async def commit(self, offsets: dict[TopicPartition, int] | None = None) -> None: ...


class KafkaConsumerNotStartedError(RuntimeError):
    """Raised when poll or commit is called before consumer startup."""


class KafkaConsumerStartupError(RuntimeError):
    """Raised when the consumer cannot join its configured group."""


class KafkaConsumerAdapter:
    """Own one group consumer configured for bounded manual-commit polling."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._consumer: ConsumerClient | None = None
        self._lifecycle_lock = asyncio.Lock()

    @property
    def is_started(self) -> bool:
        return self._consumer is not None

    async def start(self, listener: ConsumerRebalanceListener) -> None:
        async with self._lifecycle_lock:
            if self._consumer is not None:
                return
            consumer = AIOKafkaConsumer(
                bootstrap_servers=self._settings.kafka_bootstrap_servers,
                group_id=self._settings.kafka_consumer_group_id,
                client_id=f"{self._settings.kafka_client_id}-consumer",
                enable_auto_commit=False,
                auto_offset_reset="earliest",
                max_poll_records=self._settings.kafka_consumer_batch_size,
                request_timeout_ms=self._settings.kafka_request_timeout_ms,
            )
            consumer.subscribe(list(self._settings.consumer_topics), listener=listener)
            try:
                await consumer.start()
            except BaseException as exc:
                try:
                    await asyncio.shield(consumer.stop())
                except BaseException as stop_exc:
                    logger.warning(
                        "kafka.consumer.cleanup_after_start_failure",
                        extra={"error_type": type(stop_exc).__name__},
                    )
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise KafkaConsumerStartupError("Kafka consumer failed to start") from exc
            self._consumer = consumer
            logger.info(
                "kafka.consumer.started",
                extra={
                    "consumer_group": self._settings.kafka_consumer_group_id,
                    "topics": self._settings.consumer_topics,
                },
            )

    async def poll(self) -> Mapping[TopicPartition, list[ConsumerRecord]]:
        consumer = self._consumer
        if consumer is None:
            raise KafkaConsumerNotStartedError("Kafka consumer is not started")
        return await consumer.getmany(
            timeout_ms=self._settings.kafka_consumer_poll_timeout_ms,
            max_records=self._settings.kafka_consumer_batch_size,
        )

    async def commit_record(self, record: ConsumerRecord) -> None:
        consumer = self._consumer
        if consumer is None:
            raise KafkaConsumerNotStartedError("Kafka consumer is not started")
        partition = TopicPartition(record.topic, record.partition)
        # Kafka stores the next offset to read, not the last processed offset.
        await consumer.commit({partition: record.offset + 1})

    async def close(self) -> None:
        async with self._lifecycle_lock:
            consumer = self._consumer
            self._consumer = None
            if consumer is not None:
                await consumer.stop()
                logger.info("kafka.consumer.stopped")


__all__ = [
    "KafkaConsumerAdapter",
    "KafkaConsumerNotStartedError",
    "KafkaConsumerStartupError",
]
