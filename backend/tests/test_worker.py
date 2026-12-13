import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from kafka.structs import OffsetAndMetadata, TopicPartition

from settlesense import worker
from settlesense.models import OutboxEvent
from settlesense.topics import LIFECYCLE_PARTITIONS, LIFECYCLE_TOPIC


def _create_outbox(test_session, *, attempts: int = 0) -> int:
    with test_session.begin() as session:
        row = OutboxEvent(
            event_id="evt-1",
            topic="trade.execution",
            message={"event_id": "evt-1", "trade_id": "trade-1"},
            status="pending",
            attempts=attempts,
            next_attempt_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        session.add(row)
        session.flush()
        return row.id


def test_outbox_retries_with_backoff_after_publish_failure(client, monkeypatch) -> None:
    _, test_session = client
    row_id = _create_outbox(test_session)
    monkeypatch.setattr(worker, "SessionLocal", test_session)

    def fail_send(*args, **kwargs):
        raise ConnectionError("broker offline")

    monkeypatch.setattr(worker, "send", fail_send)
    worker.publish_outbox_batch(producer=object())

    with test_session() as session:
        row = session.get(OutboxEvent, row_id)
        assert row.status == "pending"
        assert row.attempts == 1
        next_attempt = row.next_attempt_at.replace(tzinfo=timezone.utc)
        assert next_attempt > datetime.now(timezone.utc)


def test_outbox_moves_to_dead_letter_after_retry_limit(client, monkeypatch) -> None:
    _, test_session = client
    row_id = _create_outbox(test_session, attempts=4)
    monkeypatch.setattr(worker, "SessionLocal", test_session)

    def fail_send(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(worker, "send", fail_send)
    dead_letters = []
    monkeypatch.setattr(
        worker,
        "send_dead_letter",
        lambda producer, message, reason, **kwargs: dead_letters.append((message, reason)),
    )
    worker.publish_outbox_batch(producer=object())

    with test_session() as session:
        row = session.get(OutboxEvent, row_id)
        assert row.status == "dead_letter"
        assert row.attempts == 5
    assert dead_letters and dead_letters[0][0]["event_id"] == "evt-1"


def test_consumer_commits_only_the_processed_partition_record() -> None:
    record = SimpleNamespace(
        topic="trade.execution",
        partition=2,
        offset=16,
    )

    class ConsumerStub:
        committed = None

        def commit(self, offsets=None):
            self.committed = offsets

    consumer = ConsumerStub()
    worker.commit_record(consumer, record)
    partition = TopicPartition("trade.execution", 2)
    assert consumer.committed == {partition: OffsetAndMetadata(17, None, -1)}


def test_worker_bootstrap_creates_all_event_and_dead_letter_topics(monkeypatch) -> None:
    created = {}

    class AdminStub:
        def __init__(self, **kwargs):
            self.topics = set()

        def list_topics(self):
            return self.topics

        def create_topics(self, topics, **kwargs):
            created.update({topic.name: topic.num_partitions for topic in topics})
            self.topics.update(created)

        def close(self):
            pass

    monkeypatch.setattr(worker, "KafkaAdminClient", AdminStub)
    worker.ensure_topics(enabled=True)

    assert set(created) == set(worker.ALL_TOPICS)
    assert created[LIFECYCLE_TOPIC] == LIFECYCLE_PARTITIONS
    assert all(partitions == 1 for topic, partitions in created.items() if topic != LIFECYCLE_TOPIC)


def test_outbox_publishes_each_trade_in_sequence_order(client, monkeypatch) -> None:
    _, test_session = client
    trade_id = str(uuid4())
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    with test_session.begin() as session:
        for sequence in (3, 1, 2):
            session.add(
                OutboxEvent(
                    event_id=str(uuid4()),
                    topic=LIFECYCLE_TOPIC,
                    message={
                        "event_id": str(uuid4()),
                        "trade_id": trade_id,
                        "sequence_number": sequence,
                    },
                    status="pending",
                    attempts=0,
                    next_attempt_at=now,
                )
            )
    monkeypatch.setattr(worker, "SessionLocal", test_session)
    sent_sequences = []
    monkeypatch.setattr(
        worker,
        "send",
        lambda producer, topic, key, message: sent_sequences.append(message["sequence_number"]),
    )

    published = worker.publish_outbox_batch(producer=object(), batch_size=3)

    assert published == 3
    assert sent_sequences == [1, 2, 3]


def _record(event_type: str = "trade.execution", payload: dict | None = None):
    message = {
        "event_id": str(uuid4()),
        "trade_id": str(uuid4()),
        "event_type": event_type,
        "sequence_number": 1,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "correlation_id": str(uuid4()),
        "payload": payload or {},
    }
    return SimpleNamespace(
        topic=event_type,
        partition=0,
        offset=4,
        value=json.dumps(message).encode("utf-8"),
    )


class ConsumerStub:
    def __init__(self):
        self.committed = []
        self.seeks = []
        self.paused = []

    def commit(self, offsets=None):
        self.committed.append(offsets)

    def seek(self, partition, offset):
        self.seeks.append((partition, offset))

    def pause(self, partition):
        self.paused.append(partition)


def test_retry_delay_grows_exponentially_and_is_capped() -> None:
    assert [worker._retry_delay(attempt) for attempt in range(1, 7)] == [1, 2, 4, 8, 16, 30]


def test_unexpected_processing_error_is_dead_lettered_after_bounded_attempts(monkeypatch) -> None:
    monkeypatch.setattr(worker, "settings", replace(worker.settings, kafka_max_retries=3))
    monkeypatch.setattr(worker.SessionLocal, "begin", lambda: nullcontext(object()))
    monkeypatch.setattr(
        worker, "process_event", lambda *_: (_ for _ in ()).throw(RuntimeError("bug"))
    )
    dead_letters = []
    monkeypatch.setattr(
        worker,
        "send_dead_letter",
        lambda producer, message, reason, **kwargs: dead_letters.append((message, reason, kwargs)),
    )
    record = _record()
    consumer = ConsumerStub()
    retries = {}
    paused_until = {}

    assert not worker.handle_consumer_record(record, consumer, object(), retries, paused_until)
    assert not worker.handle_consumer_record(record, consumer, object(), retries, paused_until)
    assert worker.handle_consumer_record(record, consumer, object(), retries, paused_until)

    assert len(dead_letters) == 1
    assert dead_letters[0][2]["source"]["offset"] == record.offset
    assert len(consumer.committed) == 1
    assert not retries


def test_database_outage_retries_without_dead_lettering_even_past_limit(monkeypatch) -> None:
    monkeypatch.setattr(worker, "settings", replace(worker.settings, kafka_max_retries=2))
    monkeypatch.setattr(worker.SessionLocal, "begin", lambda: nullcontext(object()))

    def database_down(*_):
        from sqlalchemy.exc import OperationalError

        raise OperationalError("query", {}, OSError("database unavailable"))

    monkeypatch.setattr(worker, "process_event", database_down)
    dead_letters = []
    monkeypatch.setattr(
        worker, "send_dead_letter", lambda *args, **kwargs: dead_letters.append(args)
    )
    record = _record()
    consumer = ConsumerStub()
    retries = {}
    paused_until = {}

    for _ in range(5):
        assert not worker.handle_consumer_record(record, consumer, object(), retries, paused_until)

    assert not dead_letters
    assert not consumer.committed
    assert retries[(record.topic, record.partition, record.offset)] == 5
    assert consumer.seeks[-1][1] == record.offset


def test_null_instruction_version_is_dead_lettered_and_offset_is_committed(monkeypatch) -> None:
    record = _record("settlement.instructions", {"version": None})
    consumer = ConsumerStub()
    dead_letters = []
    monkeypatch.setattr(
        worker,
        "send_dead_letter",
        lambda producer, message, reason, **kwargs: dead_letters.append((message, reason, kwargs)),
    )

    assert worker.handle_consumer_record(record, consumer, object(), {}, {})
    assert dead_letters
    assert "positive integer" in dead_letters[0][1]
    assert len(consumer.committed) == 1


def test_dlq_publish_failure_does_not_commit_malformed_record(monkeypatch) -> None:
    record = SimpleNamespace(
        topic="trade.execution",
        partition=0,
        offset=9,
        value=b"not-json",
    )
    consumer = ConsumerStub()
    monkeypatch.setattr(
        worker,
        "send_dead_letter",
        lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("broker unavailable")),
    )

    assert not worker.handle_consumer_record(record, consumer, object(), {}, {})
    assert not consumer.committed
    assert consumer.seeks[-1][1] == record.offset
