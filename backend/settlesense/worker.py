"""Outbox publisher and Kafka consumer worker."""

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from kafka import KafkaConsumer
from kafka.admin import KafkaAdminClient, NewTopic
from kafka.structs import OffsetAndMetadata, TopicPartition
from pydantic import ValidationError
from sqlalchemy import select

from settlesense.config import settings
from settlesense.database import SessionLocal
from settlesense.event_processing import process_event
from settlesense.kafka_io import create_producer, send, send_dead_letter
from settlesense.logging_utils import JsonLogFormatter
from settlesense.models import OutboxEvent, WorkerHealth
from settlesense.schemas import EventEnvelope
from settlesense.topics import ALL_TOPICS, CONSUMER_TOPICS

logger = logging.getLogger("settlesense.worker")
WORKER_NAME = "settlesense-worker"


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
            NewTopic(name, num_partitions=1, replication_factor=1)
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
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        rows = list(
            session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.status == "pending", OutboxEvent.next_attempt_at <= now)
                .order_by(OutboxEvent.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        for row in rows:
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
                        send_dead_letter(producer, row.message, row.last_error)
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
        session.commit()
    return published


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
    try:
        while True:
            if time.monotonic() - last_heartbeat >= 10:
                update_heartbeat("healthy")
                last_heartbeat = time.monotonic()
            publish_outbox_batch(producer)
            polled = consumer.poll(timeout_ms=1000, max_records=50)
            transient_failure = False
            for topic_partition, records in polled.items():
                for record in records:
                    try:
                        message = json.loads(record.value.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        malformed = {
                            "raw": record.value.decode("utf-8", errors="replace"),
                            "topic": record.topic,
                            "partition": record.partition,
                            "offset": record.offset,
                        }
                        send_dead_letter(producer, malformed, str(exc))
                        commit_record(consumer, record)
                        continue
                    try:
                        envelope = EventEnvelope.model_validate(message)
                    except ValidationError as exc:
                        send_dead_letter(producer, message, str(exc))
                        commit_record(consumer, record)
                        continue

                    try:
                        with SessionLocal.begin() as session:
                            inserted = process_event(session, envelope)
                        if inserted:
                            update_heartbeat("healthy", processed_increment=1)
                            logger.info(
                                "event_processed",
                                extra={
                                    "event_id": envelope.event_id,
                                    "trade_id": envelope.trade_id,
                                },
                            )
                        else:
                            logger.info(
                                "duplicate_event_ignored", extra={"event_id": envelope.event_id}
                            )
                        commit_record(consumer, record)
                    except ValueError as exc:
                        send_dead_letter(producer, message, str(exc))
                        commit_record(consumer, record)
                    except Exception:
                        logger.exception(
                            "event_processing_failed", extra={"event_id": envelope.event_id}
                        )
                        consumer.seek(topic_partition, record.offset)
                        time.sleep(1)
                        transient_failure = True
                        break
                if transient_failure:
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
