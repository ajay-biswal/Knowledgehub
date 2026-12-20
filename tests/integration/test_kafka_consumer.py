"""Marked live-broker test for consumer polling and explicit group commits."""

from os import environ
from uuid import uuid4

import pytest
from aiokafka.abc import ConsumerRebalanceListener
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.structs import TopicPartition

from knowledgehub.core.config import Settings
from knowledgehub.infrastructure.kafka import KafkaProducer
from knowledgehub.infrastructure.kafka_consumer import KafkaConsumerAdapter

pytestmark = pytest.mark.kafka_integration


class RebalanceListener(ConsumerRebalanceListener):
    async def on_partitions_revoked(self, revoked: set[TopicPartition]) -> None:
        del revoked

    async def on_partitions_assigned(self, assigned: set[TopicPartition]) -> None:
        del assigned


@pytest.mark.asyncio
async def test_consumer_receives_record_and_uses_manual_group_offset() -> None:
    bootstrap = environ.get("KNOWLEDGEHUB_KAFKA_TEST_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    topic = f"knowledgehub-consumer-test-{uuid4().hex}"
    group_id = f"knowledgehub-consumer-test-{uuid4().hex}"
    settings = Settings(
        _env_file=None,
        kafka_bootstrap_servers=bootstrap,
        kafka_consumer_group_id=group_id,
        kafka_consumer_topics=topic,
        kafka_consumer_batch_size=5,
        kafka_consumer_poll_timeout_ms=500,
    )
    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap, client_id="kh-consumer-test-admin")
    producer = KafkaProducer(settings)
    consumer = KafkaConsumerAdapter(settings)
    admin_started = False
    topic_created = False
    producer_started = False
    try:
        await admin.start()
        admin_started = True
        await admin.create_topics([NewTopic(topic, num_partitions=1, replication_factor=1)])
        topic_created = True
        await producer.start()
        producer_started = True
        await producer.send_json(topic, {"kind": "consumer-test", "ok": True}, key="doc-1")

        await consumer.start(RebalanceListener())
        record = None
        for _ in range(20):
            batches = await consumer.poll()
            records = [
                record for partition_records in batches.values() for record in partition_records
            ]
            if records:
                record = records[0]
                break
        assert record is not None, "Kafka consumer did not receive the produced record"
        assert record.value == b'{"kind":"consumer-test","ok":true}'
        assert record.key == b"doc-1"
        await consumer.commit_record(record)
    finally:
        await consumer.close()
        if producer_started:
            await producer.close()
        if topic_created:
            await admin.delete_topics([topic])
        if admin_started:
            await admin.close()
