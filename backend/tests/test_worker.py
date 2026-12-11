from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from kafka.structs import OffsetAndMetadata, TopicPartition

from settlesense import worker
from settlesense.models import OutboxEvent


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
        lambda producer, message, reason: dead_letters.append((message, reason)),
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
    created = []

    class AdminStub:
        def __init__(self, **kwargs):
            self.topics = set()

        def list_topics(self):
            return self.topics

        def create_topics(self, topics, **kwargs):
            created.extend(topic.name for topic in topics)
            self.topics.update(created)

        def close(self):
            pass

    monkeypatch.setattr(worker, "KafkaAdminClient", AdminStub)
    worker.ensure_topics(enabled=True)

    assert set(created) == set(worker.ALL_TOPICS)
