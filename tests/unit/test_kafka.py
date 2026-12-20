"""Kafka producer behavior tests with the aiokafka client mocked."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from knowledgehub.core.config import Settings
from knowledgehub.events import DocumentProcessingRequestedEvent, deserialize_event
from knowledgehub.infrastructure import kafka
from knowledgehub.infrastructure.kafka import (
    KafkaDeliveryError,
    KafkaMessageSerializationError,
    KafkaProducer,
    KafkaProducerNotStartedError,
)


class FakeAiokafkaProducer:
    instances = []

    def __init__(self, **configuration):
        self.configuration = configuration
        self.start_count = 0
        self.stop_count = 0
        self.sent = []
        self.start_error = None
        self.send_error = None
        self.metadata_error = None
        self.client = SimpleNamespace(fetch_all_metadata=self.fetch_metadata)
        self.instances.append(self)

    async def start(self):
        self.start_count += 1
        if self.start_error is not None:
            raise self.start_error

    async def stop(self):
        self.stop_count += 1

    async def fetch_metadata(self):
        if self.metadata_error is not None:
            raise self.metadata_error
        return object()

    async def send_and_wait(self, topic, *, value, key):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append((topic, value, key))
        return SimpleNamespace(topic=topic, partition=2, offset=17)


@pytest.fixture(autouse=True)
def fake_aiokafka(monkeypatch):
    FakeAiokafkaProducer.instances = []
    monkeypatch.setattr(kafka, "AIOKafkaProducer", FakeAiokafkaProducer)


@pytest.mark.asyncio
async def test_producer_starts_once_and_closes() -> None:
    producer = KafkaProducer(Settings(_env_file=None, kafka_producer_acks="1"))
    await asyncio.gather(producer.start(), producer.start())

    client = FakeAiokafkaProducer.instances[0]
    assert producer.is_started
    assert client.start_count == 1
    assert client.configuration["bootstrap_servers"] == "127.0.0.1:9092"
    assert client.configuration["client_id"] == "knowledgehub-api"
    assert client.configuration["acks"] == 1
    assert client.configuration["request_timeout_ms"] == 10_000

    await producer.close()
    assert not producer.is_started
    assert client.stop_count == 1


@pytest.mark.asyncio
async def test_startup_failure_closes_partial_client(monkeypatch) -> None:
    from knowledgehub.infrastructure.kafka import KafkaStartupError

    def failing_producer(**configuration):
        client = FakeAiokafkaProducer(**configuration)
        client.start_error = OSError("broker unavailable")
        return client

    monkeypatch.setattr(kafka, "AIOKafkaProducer", failing_producer)
    producer = KafkaProducer(Settings(_env_file=None))
    with pytest.raises(KafkaStartupError):
        await producer.start()
    assert FakeAiokafkaProducer.instances[0].stop_count == 1
    assert not producer.is_started


@pytest.mark.asyncio
async def test_send_json_serializes_value_and_utf8_key_and_waits_for_ack() -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    await producer.start()
    receipt = await producer.send_json("knowledgehub.events", {"name": "café"}, key="doc-7")

    assert receipt.topic == "knowledgehub.events"
    assert (receipt.partition, receipt.offset) == (2, 17)
    assert FakeAiokafkaProducer.instances[0].sent == [
        ("knowledgehub.events", b'{"name":"caf\xc3\xa9"}', b"doc-7")
    ]
    await producer.close()


@pytest.mark.asyncio
async def test_send_json_accepts_binary_key_and_rejects_non_json_values() -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    await producer.start()
    await producer.send_json("events", {"ok": True}, key=b"binary-key")
    assert FakeAiokafkaProducer.instances[0].sent[0][2] == b"binary-key"

    with pytest.raises(KafkaMessageSerializationError):
        await producer.send_json("events", {"value": object()})
    await producer.close()


@pytest.mark.asyncio
async def test_send_event_uses_central_topic_and_document_key() -> None:
    document_id = uuid4()
    event = DocumentProcessingRequestedEvent(
        organization_id=uuid4(),
        workspace_id=uuid4(),
        aggregate_id=document_id,
        correlation_id=uuid4(),
        payload={
            "document_id": document_id,
            "document_version_id": uuid4(),
            "version_number": 2,
        },
    )
    producer = KafkaProducer(Settings(_env_file=None))
    await producer.start()

    await producer.send_event(event)
    topic, value, key = FakeAiokafkaProducer.instances[0].sent[0]
    assert topic == "kh.document.processing.v1"
    assert key == str(document_id).encode()
    assert deserialize_event(value) == event
    await producer.close()


@pytest.mark.asyncio
async def test_delivery_error_is_reported_without_payload_details() -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    await producer.start()
    client = FakeAiokafkaProducer.instances[0]
    client.send_error = RuntimeError("broker failure")

    with pytest.raises(KafkaDeliveryError, match="not acknowledged") as error:
        await producer.send_json("events", {"private": "payload"})
    assert "payload" not in str(error.value)
    await producer.close()


@pytest.mark.asyncio
async def test_delivery_timeout_is_reported_as_unknown_outcome(monkeypatch) -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    await producer.start()

    async def timeout(*_args, **_kwargs):
        await _args[0]
        raise TimeoutError

    monkeypatch.setattr(kafka.asyncio, "wait_for", timeout)
    with pytest.raises(KafkaDeliveryError, match="outcome may be unknown"):
        await producer.send_json("events", {"id": 1})
    await producer.close()


@pytest.mark.asyncio
async def test_metadata_connectivity_check_does_not_publish() -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    assert not await producer.check_connection()
    await producer.start()
    client = FakeAiokafkaProducer.instances[0]

    assert await producer.check_connection()
    assert client.sent == []
    client.metadata_error = OSError("broker unavailable")
    assert not await producer.check_connection()
    await producer.close()


@pytest.mark.asyncio
async def test_send_before_start_is_rejected() -> None:
    producer = KafkaProducer(Settings(_env_file=None))
    with pytest.raises(KafkaProducerNotStartedError):
        await producer.send_json("events", {"id": 1})
