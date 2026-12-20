"""Kafka consumer adapter tests without a live broker."""

import pytest

from knowledgehub.core.config import Settings
from knowledgehub.infrastructure.kafka_consumer import KafkaConsumerAdapter


class FakeConsumer:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.topics: list[str] | None = None
        self.listener = None
        self.started = False
        self.stopped = False
        self.offsets = None

    def subscribe(self, topics, listener=None) -> None:
        self.topics = topics
        self.listener = listener

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def getmany(self, *, timeout_ms, max_records=None):
        self.poll_values = (timeout_ms, max_records)
        return {}

    async def commit(self, offsets=None) -> None:
        self.offsets = offsets


@pytest.mark.asyncio
async def test_consumer_start_poll_manual_commit_and_shutdown(monkeypatch) -> None:
    settings = Settings(
        _env_file=None,
        kafka_consumer_group_id="consumer-test",
        kafka_consumer_topics="custom.events.v1",
        kafka_consumer_batch_size=13,
        kafka_consumer_poll_timeout_ms=250,
    )
    client = FakeConsumer()
    listener = object()
    monkeypatch.setattr(
        "knowledgehub.infrastructure.kafka_consumer.AIOKafkaConsumer",
        lambda **kwargs: _configured_client(client, kwargs),
    )
    adapter = KafkaConsumerAdapter(settings)

    await adapter.start(listener)
    await adapter.poll()
    await adapter.commit_record(
        type("Record", (), {"topic": "custom.events.v1", "partition": 2, "offset": 8})()
    )
    await adapter.close()

    assert client.started and client.stopped
    assert client.topics == ["custom.events.v1"]
    assert client.listener is listener
    assert client.kwargs["group_id"] == "consumer-test"
    assert client.kwargs["enable_auto_commit"] is False
    assert client.kwargs["max_poll_records"] == 13
    assert client.poll_values == (250, 13)
    assert next(iter(client.offsets.values())) == 9


def _configured_client(client: FakeConsumer, kwargs: dict[str, object]) -> FakeConsumer:
    client.kwargs = kwargs
    return client


@pytest.mark.asyncio
async def test_consumer_rejects_poll_before_start() -> None:
    adapter = KafkaConsumerAdapter(Settings(_env_file=None))
    with pytest.raises(RuntimeError, match="not started"):
        await adapter.poll()


def test_consumer_topic_configuration_is_normalized_and_validated() -> None:
    settings = Settings(_env_file=None, kafka_consumer_topics="one.events, two.events")
    assert settings.consumer_topics == ("one.events", "two.events")

    with pytest.raises(ValueError, match="duplicates"):
        Settings(_env_file=None, kafka_consumer_topics="one.events,one.events")
