"""Dedicated command-line process for Kafka event consumption."""

from __future__ import annotations

import asyncio
import logging
import signal

from knowledgehub.core.config import get_settings
from knowledgehub.infrastructure.database import create_database
from knowledgehub.infrastructure.kafka import KafkaProducer
from knowledgehub.infrastructure.kafka_consumer import KafkaConsumerAdapter
from knowledgehub.infrastructure.storage import LocalFilesystemStorage
from knowledgehub.services.document_event_handlers import DocumentUploadedHandler
from knowledgehub.services.event_consumer import (
    EventProcessingPipeline,
    KafkaDeadLetterPublisher,
    KafkaEventWorker,
    handlers_for_contract_observer,
)


async def run_worker() -> None:
    """Run the dedicated document-processing worker; the API never consumes Kafka."""
    settings = get_settings()
    engine, session_factory = create_database(settings)
    producer = KafkaProducer(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signal_name, stop.set)

    consumer = KafkaConsumerAdapter(settings)
    handlers = handlers_for_contract_observer()
    handlers["document.uploaded"] = DocumentUploadedHandler(
        LocalFilesystemStorage(settings.document_storage_root),
        settings,
    )
    pipeline = EventProcessingPipeline(
        session_factory,
        settings.kafka_consumer_group_id,
        handlers,
    )
    worker = KafkaEventWorker(
        consumer,
        pipeline,
        KafkaDeadLetterPublisher(producer),
        settings,
    )
    try:
        await producer.start()
        await worker.run(stop)
    finally:
        await producer.close()
        await engine.dispose()


def main() -> None:
    """Configure logs and run the Kafka worker until shutdown or fatal failure."""
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
