"""Kafka-compatible lifecycle topics and the migration routing contract."""

EVENT_TYPES = (
    "trade.execution",
    "trade.confirmation",
    "settlement.instructions",
    "settlement.update",
    "risk.alert",
    "settlement.exception",
)
LIFECYCLE_TOPIC = "settlement.events"
LIFECYCLE_PARTITIONS = 6
LEGACY_TOPIC_BY_EVENT_TYPE = {
    "trade.execution": "trade.execution",
    "trade.confirmation": "trade.confirmation",
    "settlement.instructions": "settlement.instructions",
    "settlement.update": "settlement.updates",
    "risk.alert": "risk.alerts",
    "settlement.exception": "settlement.exceptions",
}
TOPIC_BY_EVENT_TYPE = {event_type: LIFECYCLE_TOPIC for event_type in EVENT_TYPES}
LEGACY_TOPICS = tuple(dict.fromkeys(LEGACY_TOPIC_BY_EVENT_TYPE.values()))
DEAD_LETTER_TOPIC = "events.dead-letter"
CONSUMER_TOPICS = (LIFECYCLE_TOPIC, *LEGACY_TOPICS)
ALL_TOPICS = (*CONSUMER_TOPICS, DEAD_LETTER_TOPIC)


def topic_for_event_type(event_type: str, source_topic: str | None = None) -> str:
    """Route new events to one ordered stream and preserve valid legacy DLQ routes."""
    if event_type not in TOPIC_BY_EVENT_TYPE:
        raise ValueError(f"No topic is configured for event type {event_type!r}")
    if source_topic == LEGACY_TOPIC_BY_EVENT_TYPE[event_type]:
        return source_topic
    return LIFECYCLE_TOPIC
