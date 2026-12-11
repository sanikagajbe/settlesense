"""Kafka-compatible topic names for lifecycle events."""

TOPIC_BY_EVENT_TYPE = {
    "trade.execution": "trade.execution",
    "trade.confirmation": "trade.confirmation",
    "settlement.instructions": "settlement.instructions",
    "settlement.update": "settlement.updates",
    "risk.alert": "risk.alerts",
    "settlement.exception": "settlement.exceptions",
}
DEAD_LETTER_TOPIC = "events.dead-letter"
CONSUMER_TOPICS = tuple(TOPIC_BY_EVENT_TYPE.values())
ALL_TOPICS = (*CONSUMER_TOPICS, DEAD_LETTER_TOPIC)
