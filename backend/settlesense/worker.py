"""Outbox publisher and Kafka consumer worker."""

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from kafka import KafkaConsumer
from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import KafkaError
from kafka.structs import OffsetAndMetadata, TopicPartition
from pydantic import ValidationError
from sqlalchemy import exists, select
from sqlalchemy.exc import (
    DisconnectionError,
    OperationalError,
)
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.orm import aliased

from settlesense.config import settings
from settlesense.database import SessionLocal
from settlesense.event_processing import process_event
from settlesense.kafka_io import create_producer, send, send_dead_letter
from settlesense.logging_utils import JsonLogFormatter
from settlesense.models import OutboxEvent, WorkerHealth
from settlesense.schemas import EventEnvelope
from settlesense.topics import ALL_TOPICS, CONSUMER_TOPICS, LIFECYCLE_PARTITIONS, LIFECYCLE_TOPIC

logger = logging.getLogger("settlesense.worker")
WORKER_NAME = "settlesense-worker"
MAX_RETRY_BACKOFF_SECONDS = 30


def update_heartbeat(
    status: str, processed_increment: int = 0, last_error: str | None = None
) -> None:
    """Persist worker liveness for the API health endpoint."""
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as session:
        health = session.get(WorkerHealth, WORKER_NAME)
        if health is None:
            session.add(
                WorkerHealth(
                    worker_name=WORKER_NAME,
                    status=status,
                    last_heartbeat=now,
                    processed_events=processed_increment,
                    last_error=last_error,
                )
            )
        else:
            health.status = status
            health.last_heartbeat = now
            health.processed_events += processed_increment
            if last_error is not None or status == "healthy":
                health.last_error = last_error


def commit_record(consumer: KafkaConsumer, record) -> None:
    """Commit only this processed record's partition offset."""
    partition = TopicPartition(record.topic, record.partition)
    consumer.commit({partition: OffsetAndMetadata(record.offset + 1, None, -1)})


def ensure_topics(enabled: bool | None = None) -> None:
    """Create the local demo topics when explicitly enabled in environment settings."""
    should_create = settings.kafka_create_topics if enabled is None else enabled
    if not should_create:
        return
    admin = KafkaAdminClient(
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        client_id="settlesense-topic-initializer",
    )
    try:
        existing = set(admin.list_topics())
        missing = [
            NewTopic(
                name,
                num_partitions=LIFECYCLE_PARTITIONS if name == LIFECYCLE_TOPIC else 1,
                replication_factor=1,
            )
            for name in ALL_TOPICS
            if name not in existing
        ]
        if missing:
            admin.create_topics(missing, timeout_ms=15_000, validate_only=False)
            required = {topic.name for topic in missing}
            deadline = time.monotonic() + 15
            while not required.issubset(set(admin.list_topics())):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Broker did not expose topics: {sorted(required)}")
                time.sleep(0.25)
    finally:
        admin.close()


def publish_outbox_batch(producer, batch_size: int = 50) -> int:
    """Publish pending outbox records; retry transient failures with bounded backoff."""
    published = 0
    with SessionLocal() as session:
        processed = 0
        while processed < batch_size:
            now = datetime.now(timezone.utc)
            earlier_event = aliased(OutboxEvent)
            has_unpublished_predecessor = exists(
                select(earlier_event.id).where(
                    earlier_event.message["trade_id"].as_string()
                    == OutboxEvent.message["trade_id"].as_string(),
                    earlier_event.message["sequence_number"].as_integer()
                    < OutboxEvent.message["sequence_number"].as_integer(),
                    earlier_event.status != "published",
                )
            )
            row = session.scalar(
                select(OutboxEvent)
                .where(
                    OutboxEvent.status == "pending",
                    OutboxEvent.next_attempt_at <= now,
                    ~has_unpublished_predecessor,
                )
                .order_by(
                    OutboxEvent.message["trade_id"].as_string(),
                    OutboxEvent.message["sequence_number"].as_integer(),
                    OutboxEvent.id,
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                break
            processed += 1
            try:
                send(producer, row.topic, row.message["trade_id"], row.message)
                row.status = "published"
                row.published_at = now
                row.last_error = None
                published += 1
            except Exception as exc:  # noqa: BLE001 - worker records delivery failure for retry
                row.attempts += 1
                row.last_error = str(exc)[:2000]
                if row.attempts >= settings.kafka_max_retries:
                    try:
                        send_dead_letter(
                            producer,
                            row.message,
                            row.last_error,
                            source={"kind": "outbox", "topic": row.topic, "event_id": row.event_id},
                        )
                        row.status = "dead_letter"
                    except Exception as dlq_error:  # noqa: BLE001
                        row.next_attempt_at = now + timedelta(seconds=30)
                        row.last_error = f"publish={row.last_error}; dlq={dlq_error}"[:2000]
                else:
                    row.next_attempt_at = now + timedelta(seconds=min(2**row.attempts, 60))
                logger.warning(
                    "outbox_publish_failed",
                    extra={"event_id": row.event_id, "attempt": row.attempts},
                )
            session.flush()
        session.commit()
    return published


def _retry_delay(attempt: int) -> float:
    """Return exponential retry delay capped so a partition eventually gets retried."""
    return float(min(2 ** min(max(attempt - 1, 0), 6), MAX_RETRY_BACKOFF_SECONDS))


def _defer_record(
    consumer: KafkaConsumer,
    record,
    retry_counts: dict[tuple[str, int, int], int],
    paused_until: dict[TopicPartition, float],
    reason: str,
) -> None:
    """Seek to an uncommitted offset and pause only its partition until backoff expires."""
    key = (record.topic, record.partition, record.offset)
    attempt = retry_counts.get(key, 0) + 1
    retry_counts[key] = attempt
    partition = TopicPartition(record.topic, record.partition)
    delay = _retry_delay(attempt)
    consumer.seek(partition, record.offset)
    consumer.pause(partition)
    paused_until[partition] = time.monotonic() + delay
    logger.warning(
        "event_retry_scheduled",
        extra={
            "event_id": key,
            "attempt": attempt,
            "retry_after_seconds": delay,
            "reason": reason[:500],
        },
    )


def _commit_or_defer(
    consumer: KafkaConsumer,
    record,
    retry_counts: dict[tuple[str, int, int], int],
    paused_until: dict[TopicPartition, float],
) -> bool:
    try:
        commit_record(consumer, record)
    except KafkaError as exc:
        _defer_record(consumer, record, retry_counts, paused_until, f"offset commit failed: {exc}")
        return False
    retry_counts.pop((record.topic, record.partition, record.offset), None)
    return True


def handle_consumer_record(
    record,
    consumer: KafkaConsumer,
    producer,
    retry_counts: dict[tuple[str, int, int], int],
    paused_until: dict[TopicPartition, float],
) -> bool:
    """Process one record; return False when only its partition must be retried later."""
    source = {
        "kind": "consumer",
        "topic": record.topic,
        "partition": record.partition,
        "offset": record.offset,
    }
    try:
        if not isinstance(record.value, bytes):
            raise TypeError("Kafka record value must be bytes")
        message = json.loads(record.value.decode("utf-8"))
    except (AttributeError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        malformed = {
            "raw": (
                record.value.decode("utf-8", errors="replace")
                if isinstance(record.value, bytes)
                else repr(record.value)
            ),
            "topic": record.topic,
            "partition": record.partition,
            "offset": record.offset,
        }
        try:
            send_dead_letter(producer, malformed, str(exc), source=source)
        except Exception as dlq_error:  # noqa: BLE001 - do not commit before DLQ confirms
            _defer_record(consumer, record, retry_counts, paused_until, str(dlq_error))
            return False
        return _commit_or_defer(consumer, record, retry_counts, paused_until)

    try:
        envelope = EventEnvelope.model_validate(message)
    except ValidationError as exc:
        try:
            send_dead_letter(producer, message, str(exc), source=source)
        except Exception as dlq_error:  # noqa: BLE001 - do not commit before DLQ confirms
            _defer_record(consumer, record, retry_counts, paused_until, str(dlq_error))
            return False
        return _commit_or_defer(consumer, record, retry_counts, paused_until)

    try:
        with SessionLocal.begin() as session:
            inserted = process_event(session, envelope)
        if inserted:
            update_heartbeat("healthy", processed_increment=1)
            logger.info(
                "event_processed",
                extra={"event_id": envelope.event_id, "trade_id": envelope.trade_id},
            )
        else:
            logger.info("duplicate_event_ignored", extra={"event_id": envelope.event_id})
    except (OperationalError, DisconnectionError, SQLAlchemyTimeoutError) as exc:
        # A temporary database outage must never turn a valid event into a dead letter.
        _defer_record(consumer, record, retry_counts, paused_until, str(exc))
        return False
    except Exception as exc:  # noqa: BLE001 - bounded retries protect the partition from poison events
        key = (record.topic, record.partition, record.offset)
        attempt = retry_counts.get(key, 0) + 1
        if attempt < max(1, settings.kafka_max_retries):
            logger.exception(
                "event_processing_failed",
                extra={"event_id": envelope.event_id, "attempt": attempt},
            )
            _defer_record(consumer, record, retry_counts, paused_until, str(exc))
            return False
        try:
            send_dead_letter(producer, message, str(exc), source=source)
        except Exception as dlq_error:  # noqa: BLE001 - retain the original offset until DLQ confirms
            _defer_record(consumer, record, retry_counts, paused_until, str(dlq_error))
            return False
        logger.error(
            "event_dead_lettered_after_retries",
            extra={"event_id": envelope.event_id, "attempt": attempt},
        )
        return _commit_or_defer(consumer, record, retry_counts, paused_until)

    return _commit_or_defer(consumer, record, retry_counts, paused_until)


def run_worker() -> None:
    """Continuously publish outbox messages and consume lifecycle topics."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    logging.basicConfig(level=settings.log_level, handlers=[handler], force=True)
    ensure_topics()
    producer = create_producer()
    consumer = KafkaConsumer(
        *CONSUMER_TOPICS,
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        group_id=settings.kafka_consumer_group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    logger.info("worker_started", extra={"topics": CONSUMER_TOPICS})
    last_heartbeat = 0.0
    retry_counts: dict[tuple[str, int, int], int] = {}
    paused_until: dict[TopicPartition, float] = {}
    try:
        while True:
            now = time.monotonic()
            for partition, retry_at in list(paused_until.items()):
                if now >= retry_at:
                    consumer.resume(partition)
                    paused_until.pop(partition, None)
            if time.monotonic() - last_heartbeat >= 10:
                try:
                    update_heartbeat("healthy")
                except (OperationalError, DisconnectionError, SQLAlchemyTimeoutError):
                    logger.exception("worker_heartbeat_database_unavailable")
                last_heartbeat = time.monotonic()
            try:
                publish_outbox_batch(producer)
            except (OperationalError, DisconnectionError, SQLAlchemyTimeoutError):
                logger.exception("outbox_database_unavailable")
            polled = consumer.poll(timeout_ms=1000, max_records=50)
            for _topic_partition, records in polled.items():
                for record in records:
                    if not handle_consumer_record(
                        record, consumer, producer, retry_counts, paused_until
                    ):
                        break
    except KeyboardInterrupt:
        logger.info("worker_stopping")
    finally:
        try:
            update_heartbeat("stopped")
        except Exception:  # noqa: BLE001 - do not block process shutdown
            logger.exception("worker_shutdown_heartbeat_failed")
        consumer.close()
        producer.flush(timeout=10)
        producer.close()


if __name__ == "__main__":
    run_worker()
