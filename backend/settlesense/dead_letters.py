"""Inspect or safely redrive one event from the Kafka dead-letter topic."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from typing import Any

from kafka import KafkaConsumer
from kafka.structs import TopicPartition
from pydantic import ValidationError
from sqlalchemy import select

from settlesense.config import settings
from settlesense.database import SessionLocal
from settlesense.kafka_io import create_producer, send
from settlesense.models import OutboxEvent
from settlesense.schemas import EventEnvelope
from settlesense.topics import (
    DEAD_LETTER_TOPIC,
    LEGACY_TOPIC_BY_EVENT_TYPE,
    TOPIC_BY_EVENT_TYPE,
    topic_for_event_type,
)


def _consumer() -> KafkaConsumer:
    return KafkaConsumer(
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        enable_auto_commit=False,
        group_id=None,
    )


def _decode_record(record) -> dict[str, Any]:
    try:
        value = json.loads(record.value.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        value = {
            "malformed_dead_letter_json": str(exc),
            "raw": record.value.decode("utf-8", "replace"),
        }
    return {
        "dead_letter_topic": record.topic,
        "partition": record.partition,
        "offset": record.offset,
        "value": value,
    }


def inspect_dead_letters(limit: int = 20, timeout_seconds: float = 5.0) -> list[dict[str, Any]]:
    """Read dead-letter records from the beginning without joining or committing a group."""
    if limit < 1:
        raise ValueError("limit must be positive")
    consumer = _consumer()
    try:
        partitions = consumer.partitions_for_topic(DEAD_LETTER_TOPIC)
        if not partitions:
            raise RuntimeError(f"Topic {DEAD_LETTER_TOPIC!r} does not exist or has no partitions")
        topic_partitions = [TopicPartition(DEAD_LETTER_TOPIC, number) for number in partitions]
        consumer.assign(topic_partitions)
        consumer.seek_to_beginning(*topic_partitions)
        deadline = time.monotonic() + timeout_seconds
        results: list[dict[str, Any]] = []
        while len(results) < limit and time.monotonic() < deadline:
            polled = consumer.poll(timeout_ms=250, max_records=limit - len(results))
            for records in polled.values():
                results.extend(_decode_record(record) for record in records)
        return results
    finally:
        consumer.close()


def _validated_original(value: dict[str, Any]) -> tuple[EventEnvelope, str]:
    if not isinstance(value, dict) or not isinstance(value.get("original"), dict):
        raise ValueError("Dead-letter record has no object-valued 'original' event")
    try:
        envelope = EventEnvelope.model_validate(value["original"])
    except ValidationError as exc:
        raise ValueError(f"Original event is still invalid and cannot be replayed: {exc}") from exc
    topic = TOPIC_BY_EVENT_TYPE.get(envelope.event_type)
    if topic is None:
        raise ValueError(f"No destination topic is configured for {envelope.event_type!r}")
    source = value.get("source")
    source_topic = source.get("topic") if isinstance(source, dict) else None
    allowed_source_topics = {topic, LEGACY_TOPIC_BY_EVENT_TYPE[envelope.event_type]}
    if source_topic and source_topic not in allowed_source_topics:
        raise ValueError("Dead-letter source topic does not match the event type destination")
    return envelope, topic_for_event_type(envelope.event_type, source_topic)


def read_dead_letter_at(
    partition: int, offset: int, timeout_seconds: float = 5.0
) -> dict[str, Any]:
    """Fetch one exact dead-letter record by broker partition and offset."""
    if partition < 0 or offset < 0:
        raise ValueError("partition and offset must be non-negative")
    consumer = _consumer()
    topic_partition = TopicPartition(DEAD_LETTER_TOPIC, partition)
    try:
        consumer.assign([topic_partition])
        consumer.seek(topic_partition, offset)
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            polled = consumer.poll(timeout_ms=250, max_records=100)
            for records in polled.values():
                for record in records:
                    if record.offset == offset:
                        return _decode_record(record)["value"]
                    if record.offset > offset:
                        raise ValueError("Dead-letter record offset is no longer available")
        raise TimeoutError(f"No dead-letter record at partition {partition}, offset {offset}")
    finally:
        consumer.close()


def replay_dead_letter(partition: int, offset: int) -> dict[str, str]:
    """Redrive the original event unchanged; the event ID makes repeats idempotent."""
    dead_letter = read_dead_letter_at(partition, offset)
    envelope, topic = _validated_original(dead_letter)
    source = dead_letter.get("source")
    outbox_event_id = source.get("event_id") if isinstance(source, dict) else None
    if isinstance(source, dict) and source.get("kind") == "outbox":
        if outbox_event_id != str(envelope.event_id):
            raise ValueError("Outbox dead-letter event ID does not match its original envelope")
        with SessionLocal() as session:
            outbox_row = session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_id == outbox_event_id)
            )
            if outbox_row is None or outbox_row.message.get("event_id") != outbox_event_id:
                raise ValueError("The source outbox row for this dead letter was not found")
    producer = create_producer()
    try:
        send(producer, topic, str(envelope.trade_id), dead_letter["original"])
    finally:
        producer.close()
    if isinstance(source, dict) and source.get("kind") == "outbox":
        with SessionLocal.begin() as session:
            outbox_row = session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_id == outbox_event_id).with_for_update()
            )
            if outbox_row is None:
                raise ValueError("The source outbox row disappeared after replay")
            outbox_row.status = "published"
            outbox_row.published_at = datetime.now(timezone.utc)
            outbox_row.last_error = None
    return {"event_id": str(envelope.event_id), "topic": topic}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="show dead-letter records without modifying them")
    inspect.add_argument("--limit", type=int, default=20)
    replay = commands.add_parser("replay", help="redrive one valid original event by DLQ offset")
    replay.add_argument("--partition", type=int, required=True)
    replay.add_argument("--offset", type=int, required=True)
    args = parser.parse_args()

    try:
        if args.command == "inspect":
            result = inspect_dead_letters(limit=args.limit)
        else:
            result = replay_dead_letter(args.partition, args.offset)
    except (RuntimeError, TimeoutError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
