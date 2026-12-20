"""Central Kafka topic names, event routing, and document partition keys."""

from dataclasses import dataclass
from enum import StrEnum

from knowledgehub.events.contracts import KnowledgeHubEvent


class KafkaTopic(StrEnum):
    DOCUMENT_UPLOADED = "kh.document.uploaded.v1"
    DOCUMENT_PROCESSING = "kh.document.processing.v1"
    DOCUMENT_PROCESSING_RETRY = "kh.document.processing.retry.v1"
    DOCUMENT_PROCESSING_DLQ = "kh.document.processing.dlq.v1"


DEFAULT_CONSUMER_TOPICS = (
    KafkaTopic.DOCUMENT_UPLOADED.value,
    KafkaTopic.DOCUMENT_PROCESSING.value,
)


@dataclass(frozen=True, slots=True)
class TopicDefinition:
    topic: KafkaTopic
    event_types: tuple[str, ...]
    reserved: bool = False


TOPIC_DEFINITIONS: dict[KafkaTopic, TopicDefinition] = {
    KafkaTopic.DOCUMENT_UPLOADED: TopicDefinition(
        topic=KafkaTopic.DOCUMENT_UPLOADED,
        event_types=("document.uploaded",),
    ),
    KafkaTopic.DOCUMENT_PROCESSING: TopicDefinition(
        topic=KafkaTopic.DOCUMENT_PROCESSING,
        event_types=(
            "document.processing.requested",
            "document.extraction.completed",
            "document.chunking.completed",
            "document.embedding.requested",
            "document.processing.failed",
        ),
    ),
    KafkaTopic.DOCUMENT_PROCESSING_RETRY: TopicDefinition(
        topic=KafkaTopic.DOCUMENT_PROCESSING_RETRY,
        event_types=(),
        reserved=True,
    ),
    KafkaTopic.DOCUMENT_PROCESSING_DLQ: TopicDefinition(
        topic=KafkaTopic.DOCUMENT_PROCESSING_DLQ,
        event_types=(),
        reserved=True,
    ),
}

EVENT_TOPIC_MAP: dict[str, KafkaTopic] = {
    event_type: definition.topic
    for definition in TOPIC_DEFINITIONS.values()
    if not definition.reserved
    for event_type in definition.event_types
}


def topic_for(event: KnowledgeHubEvent) -> KafkaTopic:
    """Return the normal publication topic for a supported typed event."""
    return EVENT_TOPIC_MAP[event.event_type]


def partition_key_for(event: KnowledgeHubEvent) -> str:
    """Use document identity so all versions/stages for one document share order."""
    return str(event.payload.document_id)
