from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from kafka import KafkaConsumer
from sqlalchemy import func, select

from settlesense import worker
from settlesense.config import settings
from settlesense.event_processing import process_event
from settlesense.kafka_io import create_producer, send
from settlesense.models import (
    Counterparty,
    OutboxEvent,
    Simulation,
    Trade,
    TradeEvent,
)
from settlesense.schemas import EventEnvelope
from settlesense.topics import LIFECYCLE_PARTITIONS, LIFECYCLE_TOPIC

pytestmark = pytest.mark.integration


def _trade_rows(sessions, event_count: int = 0) -> tuple[str, str, list[EventEnvelope]]:
    simulation_id = str(uuid4())
    trade_id = str(uuid4())
    counterparty_id = str(uuid4())
    correlation_id = str(uuid4())
    occurred_at = datetime.now(timezone.utc)
    event_specs = [
        ("trade.execution", 1, {"instrument_type": "equity"}),
        ("trade.confirmation", 2, {"confirmed": True}),
        (
            "settlement.instructions",
            3,
            {"version": 1, "matched": True, "cash_account": "CASH-TEST"},
        ),
        ("settlement.update", 4, {"outcome": "failed", "reason_code": "synthetic_test"}),
    ]
    events = [
        EventEnvelope(
            event_id=uuid4(),
            trade_id=trade_id,
            event_type=event_type,
            sequence_number=sequence,
            occurred_at=occurred_at + timedelta(seconds=sequence),
            correlation_id=correlation_id,
            payload=payload,
        )
        for event_type, sequence, payload in event_specs[:event_count]
    ]
    with sessions.begin() as session:
        session.add(
            Simulation(
                id=simulation_id,
                seed=91,
                requested_count=1,
                as_of_date=date.today(),
                status="queued",
            )
        )
        session.add(
            Counterparty(id=counterparty_id, name="Integration Counterparty", region="Test")
        )
        session.add(
            Trade(
                id=trade_id,
                simulation_id=simulation_id,
                counterparty_id=counterparty_id,
                instrument_type="equity",
                quantity=100,
                trade_value=10000,
                currency="USD",
                side="buy",
                executed_at=occurred_at,
                expected_settlement_date=date.today() + timedelta(days=1),
                cash_available=10000,
                securities_available=100,
                scenario="successful",
            )
        )
        for event in events:
            session.add(
                OutboxEvent(
                    event_id=str(event.event_id),
                    topic=LIFECYCLE_TOPIC,
                    message=event.model_dump(mode="json"),
                    status="published",
                    published_at=occurred_at,
                )
            )
    return simulation_id, trade_id, events


def _event(event_type: str, trade_id: str, sequence: int, correlation_id: str) -> EventEnvelope:
    return EventEnvelope(
        event_id=uuid4(),
        trade_id=trade_id,
        event_type=event_type,
        sequence_number=sequence,
        occurred_at=datetime.now(timezone.utc) + timedelta(seconds=sequence),
        correlation_id=correlation_id,
        payload={"confirmed": True},
    )


def _consume_first_without_offset_commit(
    bootstrap_servers: str,
    database_url: str,
    group_id: str,
    ready_queue,
    start_event,
) -> None:
    from kafka import KafkaConsumer
    from kafka.structs import OffsetAndMetadata
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from settlesense.event_processing import process_event as process_one
    from settlesense.schemas import EventEnvelope as Envelope
    from settlesense.topics import LIFECYCLE_TOPIC as topic

    engine = create_engine(database_url, pool_pre_ping=True)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    consumer = KafkaConsumer(
        bootstrap_servers=bootstrap_servers.split(","),
        group_id=group_id,
        enable_auto_commit=False,
        auto_offset_reset="latest",
        session_timeout_ms=6000,
        heartbeat_interval_ms=2000,
    )
    consumer.subscribe([topic])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        consumer.poll(timeout_ms=200, max_records=1)
        assignments = consumer.assignment()
        positions = {partition: consumer.position(partition) for partition in assignments}
        if assignments and all(position is not None for position in positions.values()):
            consumer.commit(
                {
                    partition: OffsetAndMetadata(position, None, -1)
                    for partition, position in positions.items()
                }
            )
            ready_queue.put("ready")
            break
    else:
        ready_queue.put("failed to join consumer group")
        return

    if not start_event.wait(30):
        ready_queue.put("parent did not start worker batch")
        return
    while True:
        polled = consumer.poll(timeout_ms=1000, max_records=50)
        for records in polled.values():
            if not records:
                continue
            record = records[0]
            envelope = Envelope.model_validate(json.loads(record.value.decode("utf-8")))
            with sessions.begin() as session:
                process_one(session, envelope)
            ready_queue.put(("processed", str(envelope.event_id), len(records)))
            while True:
                time.sleep(1)


def test_postgres_serializes_duplicate_and_out_of_order_deliveries(
    integration_services, monkeypatch
) -> None:
    sessions = integration_services.sessions
    _, trade_id, events = _trade_rows(sessions, event_count=3)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    duplicate = events[0]
    duplicate_barrier = Barrier(2)

    def persist_duplicate() -> bool:
        with sessions.begin() as session:
            duplicate_barrier.wait(timeout=10)
            return process_event(session, duplicate)

    with ThreadPoolExecutor(max_workers=2) as executor:
        duplicate_results = list(executor.map(lambda _: persist_duplicate(), range(2)))
    assert sorted(duplicate_results) == [False, True]

    out_of_order = [
        EventEnvelope(
            event_id=uuid4(),
            trade_id=trade_id,
            event_type="settlement.update",
            sequence_number=4,
            occurred_at=datetime.now(timezone.utc),
            correlation_id=events[0].correlation_id,
            payload={"outcome": "failed"},
        ),
        events[1],
    ]
    order_barrier = Barrier(2)

    def persist_event(event: EventEnvelope) -> bool:
        with sessions.begin() as session:
            order_barrier.wait(timeout=10)
            return process_event(session, event)

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(persist_event, out_of_order))

    with sessions() as session:
        trade = session.get(Trade, trade_id)
        event_count = session.scalar(
            select(func.count()).select_from(TradeEvent).where(TradeEvent.trade_id == trade_id)
        )
        assert trade.status == "failed"
        assert trade.last_event_sequence == 4
        assert event_count == 3


def test_six_partition_lifecycle_topic_distributes_two_consumers_and_preserves_trade_order(
    integration_services,
) -> None:
    ensure = worker.ensure_topics
    ensure(enabled=True)
    group_id = f"settlesense-integration-{uuid4()}"
    consumers = [
        KafkaConsumer(
            bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
            group_id=group_id,
            enable_auto_commit=False,
            auto_offset_reset="latest",
            session_timeout_ms=10000,
            heartbeat_interval_ms=3000,
        )
        for _ in range(2)
    ]
    producer = create_producer()
    try:
        for consumer in consumers:
            consumer.subscribe([LIFECYCLE_TOPIC])
        deadline = time.monotonic() + 40
        assignments = [set(), set()]
        while time.monotonic() < deadline:
            for index, consumer in enumerate(consumers):
                consumer.poll(timeout_ms=200, max_records=10)
                assignments[index] = set(consumer.assignment())
            if all(assignments):
                partitions = consumers[0].partitions_for_topic(LIFECYCLE_TOPIC)
                if (
                    assignments[0].isdisjoint(assignments[1])
                    and len(assignments[0] | assignments[1]) == LIFECYCLE_PARTITIONS
                ):
                    assert partitions is not None and len(partitions) == LIFECYCLE_PARTITIONS
                    break
        else:
            pytest.fail(f"Two consumers did not divide {LIFECYCLE_TOPIC} partitions: {assignments}")

        expected = {}
        for _ in range(24):
            trade_id = str(uuid4())
            correlation_id = str(uuid4())
            emitted = [
                _event("trade.execution", trade_id, 1, correlation_id),
                _event("trade.confirmation", trade_id, 2, correlation_id),
                EventEnvelope(
                    event_id=uuid4(),
                    trade_id=trade_id,
                    event_type="settlement.instructions",
                    sequence_number=3,
                    occurred_at=datetime.now(timezone.utc),
                    correlation_id=correlation_id,
                    payload={"version": 1, "matched": True},
                ),
            ]
            expected[trade_id] = [str(event.event_id) for event in emitted]
            for event in emitted:
                send(producer, LIFECYCLE_TOPIC, trade_id, event.model_dump(mode="json"))

        received = 0
        by_trade: dict[str, list[tuple[int, int, int]]] = {}
        delivery_consumer = {}
        deadline = time.monotonic() + 60
        while received < sum(map(len, expected.values())) and time.monotonic() < deadline:
            for index, consumer in enumerate(consumers):
                polled = consumer.poll(timeout_ms=200, max_records=100)
                for records in polled.values():
                    for record in records:
                        message = json.loads(record.value.decode("utf-8"))
                        trade_id = message["trade_id"]
                        by_trade.setdefault(trade_id, []).append(
                            (record.partition, message["sequence_number"], record.offset)
                        )
                        delivery_consumer[record.partition] = index
                        received += 1
        assert received == sum(map(len, expected.values()))
        assert set(delivery_consumer.values()) == {0, 1}
        for _trade_id, messages in by_trade.items():
            assert [sequence for _, sequence, _ in messages] == [1, 2, 3]
            assert len({partition for partition, _, _ in messages}) == 1
            assert [offset for _, _, offset in messages] == sorted(
                offset for _, _, offset in messages
            )
    finally:
        producer.close()
        for consumer in consumers:
            consumer.close()


def test_concurrent_outbox_publishers_keep_each_trade_in_sequence(
    integration_services, monkeypatch
):
    sessions = integration_services.sessions
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    _, trade_id, events = _trade_rows(sessions, event_count=4)
    with sessions.begin() as session:
        for event in events:
            row = session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_id == str(event.event_id))
            )
            row.status = "pending"
            row.published_at = None
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    group_id = f"settlesense-outbox-order-{uuid4()}"
    consumer = KafkaConsumer(
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        group_id=group_id,
        enable_auto_commit=False,
        auto_offset_reset="latest",
    )
    consumer.subscribe([LIFECYCLE_TOPIC])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not consumer.assignment():
        consumer.poll(timeout_ms=200, max_records=10)
    assert consumer.assignment(), "test consumer did not receive a partition"

    publisher_barrier = Barrier(2)

    def publish_pending() -> int:
        producer = create_producer()
        try:
            publisher_barrier.wait(timeout=10)
            count = 0
            while worker.publish_outbox_batch(producer, batch_size=1):
                count += 1
            return count
        finally:
            producer.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(lambda _: publish_pending(), range(2)))

        received = []
        event_ids = {str(event.event_id) for event in events}
        deadline = time.monotonic() + 30
        while len(received) < len(events) and time.monotonic() < deadline:
            for records in consumer.poll(timeout_ms=250, max_records=20).values():
                for record in records:
                    message = json.loads(record.value.decode("utf-8"))
                    if message.get("trade_id") == trade_id:
                        received.append(
                            (message["event_id"], message["sequence_number"], record.offset)
                        )
        assert {event_id for event_id, _, _ in received} == event_ids
        assert [sequence for _, sequence, _ in received] == [1, 2, 3, 4]
        assert [offset for _, _, offset in received] == sorted(offset for _, _, offset in received)
    finally:
        consumer.close()


def test_worker_killed_mid_batch_replays_uncommitted_event_idempotently(
    integration_services, monkeypatch
) -> None:
    sessions = integration_services.sessions
    _, trade_id, events = _trade_rows(sessions, event_count=4)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    group_id = f"settlesense-kill-recovery-{uuid4()}"
    context = multiprocessing.get_context("spawn")
    ready_queue = context.Queue()
    start_event = context.Event()
    child = context.Process(
        target=_consume_first_without_offset_commit,
        args=(
            settings.kafka_bootstrap_servers,
            os.environ["SETTLESENSE_TEST_DATABASE_URL"],
            group_id,
            ready_queue,
            start_event,
        ),
    )
    child.start()
    producer = create_producer()
    consumer = None
    try:
        assert ready_queue.get(timeout=40) == "ready"
        for event in events:
            send(producer, LIFECYCLE_TOPIC, trade_id, event.model_dump(mode="json"))
        start_event.set()
        child_signal = ready_queue.get(timeout=30)
        assert child_signal[0] == "processed"
        assert child_signal[2] >= 2, "worker did not have a multi-record batch in flight"
        child.terminate()
        child.join(timeout=10)
        assert not child.is_alive()

        # Let the broker expire the killed consumer's membership before rejoining.
        time.sleep(7)
        consumer = KafkaConsumer(
            bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
            group_id=group_id,
            enable_auto_commit=False,
            auto_offset_reset="latest",
            session_timeout_ms=6000,
            heartbeat_interval_ms=2000,
        )
        consumer.subscribe([LIFECYCLE_TOPIC])
        retry_counts = {}
        paused_until = {}
        seen_event_ids = set()
        deadline = time.monotonic() + 45
        while (
            seen_event_ids != {str(event.event_id) for event in events}
            and time.monotonic() < deadline
        ):
            polled = consumer.poll(timeout_ms=500, max_records=50)
            for records in polled.values():
                for record in records:
                    message = json.loads(record.value.decode("utf-8"))
                    if message["trade_id"] != trade_id:
                        continue
                    assert worker.handle_consumer_record(
                        record, consumer, producer, retry_counts, paused_until
                    )
                    seen_event_ids.add(message["event_id"])
        assert seen_event_ids == {str(event.event_id) for event in events}
        with sessions() as session:
            count = session.scalar(
                select(func.count()).select_from(TradeEvent).where(TradeEvent.trade_id == trade_id)
            )
            trade = session.get(Trade, trade_id)
            assert count == 4
            assert trade.status == "failed"
            assert trade.last_event_sequence == 4
    finally:
        child.terminate()
        child.join(timeout=5)
        if consumer is not None:
            consumer.close()
        producer.close()


def test_outbox_survives_redpanda_stop_and_restart(integration_services, monkeypatch) -> None:
    if os.getenv("SETTLESENSE_RESTART_BROKER") != "1":
        pytest.skip("SETTLESENSE_RESTART_BROKER=1 enables the Docker restart scenario")
    monkeypatch.setattr(worker, "SessionLocal", integration_services.sessions)
    _, trade_id, events = _trade_rows(integration_services.sessions, event_count=1)
    event = events[0]
    with integration_services.sessions.begin() as session:
        row = session.scalar(select(OutboxEvent).where(OutboxEvent.event_id == str(event.event_id)))
        row.status = "pending"
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    project_root = Path(__file__).resolve().parents[3]
    compose_file = project_root / "infrastructure" / "docker-compose.yml"
    producer = create_producer()
    try:
        try:
            subprocess.run(
                ["docker", "compose", "-f", str(compose_file), "stop", "redpanda"],
                check=True,
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=60,
            )
            worker.publish_outbox_batch(producer, batch_size=1)
            with integration_services.sessions() as session:
                row = session.scalar(
                    select(OutboxEvent).where(OutboxEvent.event_id == str(event.event_id))
                )
                assert row.status == "pending"
                assert row.attempts >= 1
        finally:
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    str(compose_file),
                    "up",
                    "-d",
                    "--wait",
                    "--wait-timeout",
                    "120",
                    "redpanda",
                ],
                check=True,
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=150,
            )
        producer.close()
        producer = create_producer()
        worker.ensure_topics(enabled=True)
        with integration_services.sessions.begin() as session:
            row = session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_id == str(event.event_id))
            )
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        assert worker.publish_outbox_batch(producer, batch_size=1) == 1
        with integration_services.sessions() as session:
            row = session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_id == str(event.event_id))
            )
            assert row.status == "published"
            assert row.message["trade_id"] == trade_id
    finally:
        producer.close()
