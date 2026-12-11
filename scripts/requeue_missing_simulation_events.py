"""Requeue published outbox events missing from one simulation's event history."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select

from settlesense.database import SessionLocal
from settlesense.models import OutboxEvent, Simulation, Trade, TradeEvent


def find_missing(session, simulation_id: str) -> tuple[list[OutboxEvent], Counter[str]]:
    """Return one published outbox row per unpersisted event ID and status counts."""
    if session.get(Simulation, simulation_id) is None:
        raise ValueError(f"Simulation not found: {simulation_id}")

    rows = list(
        session.scalars(
            select(OutboxEvent)
            .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
            .where(Trade.simulation_id == simulation_id)
            .order_by(OutboxEvent.id)
        )
    )
    persisted_ids = set(
        session.scalars(
            select(TradeEvent.event_id)
            .join(Trade, TradeEvent.trade_id == Trade.id)
            .where(Trade.simulation_id == simulation_id)
        )
    )

    rows_by_event: dict[str, list[OutboxEvent]] = defaultdict(list)
    for row in rows:
        rows_by_event[row.event_id].append(row)

    missing_rows: list[OutboxEvent] = []
    skipped: Counter[str] = Counter()
    for event_id, event_rows in rows_by_event.items():
        if event_id in persisted_ids:
            continue
        if any(row.status == "pending" for row in event_rows):
            skipped["already_pending"] += 1
            continue
        published = next((row for row in event_rows if row.status == "published"), None)
        if published is None:
            skipped["no_published_outbox_row"] += 1
            continue
        missing_rows.append(published)
    return missing_rows, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("simulation_id", help="Simulation UUID to reconcile")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Reset missing published outbox rows to pending so the worker republishes them",
    )
    args = parser.parse_args()

    with SessionLocal() as session:
        missing_rows, skipped = find_missing(session, args.simulation_id)
        by_topic = Counter(row.topic for row in missing_rows)
        print(f"Missing event IDs eligible for requeue: {len(missing_rows)}")
        print(f"By topic: {dict(sorted(by_topic.items()))}")
        if skipped:
            print(f"Skipped: {dict(sorted(skipped.items()))}")
        if not args.apply:
            print("Dry run only. Add --apply to requeue these events.")
            return

        now = datetime.now(timezone.utc)
        for row in missing_rows:
            row.status = "pending"
            row.attempts = 0
            row.next_attempt_at = now
            row.published_at = None
            row.last_error = None
        session.commit()
        print(f"Requeued {len(missing_rows)} outbox rows. The worker can now publish them.")


if __name__ == "__main__":
    main()
