"""Optional live-broker test for the local Kafka event backbone."""

import asyncio
from os import environ
from uuid import uuid4

import pytest
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic

from knowledgehub.core.config import Settings
from knowledgehub.infrastructure.kafka import KafkaProducer

pytestmark = pytest.mark.kafka_integration


@pytest.mark.asyncio
async def test_kafka_json_message_round_trip() -> None:
    bootstrap_servers = environ.get("KNOWLEDGEHUB_KAFKA_TEST_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    topic = f"knowledgehub-kafka-test-{uuid4().hex}"
    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap_servers, client_id="kh-test-admin")
    producer = KafkaProducer(Settings(_env_file=None, kafka_bootstrap_servers=bootstrap_servers))
    consumer: AIOKafkaConsumer | None = None
    admin_started = False
    topic_created = False
    consumer_started = False
    try:
        await admin.start()
        admin_started = True
        await admin.create_topics([NewTopic(topic, num_partitions=1, replication_factor=1)])
        topic_created = True
        await producer.start()
        await producer.send_json(topic, {"kind": "integration-test", "ok": True}, key="doc-1")
        consumer = AIOKafkaConsumer(
            topic,
            bootstrap_servers=bootstrap_servers,
            client_id="kh-test-consumer",
            group_id=f"kh-test-{uuid4().hex}",
            auto_offset_reset="earliest",
            enable_auto_commit=False,
        )
        await consumer.start()
        consumer_started = True
        record = await asyncio.wait_for(consumer.getone(), timeout=10)
        assert record.key == b"doc-1"
        assert record.value == b'{"kind":"integration-test","ok":true}'
    finally:
        if consumer is not None and consumer_started:
            await consumer.stop()
        await producer.close()
        if topic_created:
            await admin.delete_topics([topic])
        if admin_started:
            await admin.close()
