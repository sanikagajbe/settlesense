"""Small Kafka-compatible producer helpers, loaded only by the worker."""

import json
from typing import Any

from kafka import KafkaProducer
from kafka.errors import KafkaError

from settlesense.config import settings
from settlesense.topics import DEAD_LETTER_TOPIC


def create_producer() -> KafkaProducer:
    return KafkaProducer(
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        key_serializer=lambda value: value.encode("utf-8"),
        value_serializer=lambda value: json.dumps(value).encode("utf-8"),
        acks="all",
        retries=0,
        request_timeout_ms=10_000,
    )


def send_dead_letter(producer: KafkaProducer, payload: dict[str, Any], reason: str) -> None:
    producer.send(
        DEAD_LETTER_TOPIC,
        key=str(payload.get("trade_id", "unknown")),
        value={"original": payload, "reason": reason},
    ).get(timeout=10)


def send(producer: KafkaProducer, topic: str, key: str, value: dict[str, Any]) -> None:
    try:
        producer.send(topic, key=key, value=value).get(timeout=10)
    except KafkaError:
        raise
