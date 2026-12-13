"""Idempotent persistence and lifecycle state updates for incoming events."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from settlesense.models import (
    ExceptionRecord,
    OutboxEvent,
    SettlementInstruction,
    SettlementOutcome,
    Simulation,
    Trade,
    TradeEvent,
)
from settlesense.schemas import EventEnvelope


def process_event(session: Session, event: EventEnvelope) -> bool:
    """Persist one event; return False when its event ID was already processed."""
    trade_id = str(event.trade_id)
    correlation_id = str(event.correlation_id)
    # Lock the trade row before checking deduplication or updating status. This
    # serializes duplicate and out-of-order deliveries across consumer threads.
    trade = session.scalar(select(Trade).where(Trade.id == trade_id).with_for_update())
    if trade is None:
        raise ValueError(f"Event references unknown trade {trade_id}")
    event_id = str(event.event_id)
    if session.get(TradeEvent, event_id) is not None:
        return False

    session.add(
        TradeEvent(
            event_id=event_id,
            trade_id=trade_id,
            event_type=event.event_type,
            sequence_number=event.sequence_number,
            schema_version=event.schema_version,
            occurred_at=event.occurred_at,
            correlation_id=correlation_id,
            payload=event.payload,
            replay_of=str(event.replay_of) if event.replay_of else None,
        )
    )
    # Persist the referenced event row first so PostgreSQL can enforce the
    # exceptions.source_event_id foreign key when an exception is added below.
    # This remains inside the caller's transaction and is rolled back together.
    session.flush()

    is_replay = event.replay_of is not None
    if event.event_type == "settlement.instructions" and not is_replay:
        session.add(
            SettlementInstruction(
                trade_id=trade_id,
                version=int(event.payload.get("version", 1)),
                securities_account=str(event.payload.get("securities_account", "UNKNOWN")),
                cash_account=str(event.payload.get("cash_account", "UNKNOWN")),
                place_of_settlement=str(event.payload.get("place_of_settlement", "UNKNOWN")),
                matched=bool(event.payload.get("matched", False)),
            )
        )
    elif event.event_type == "settlement.exception" and not is_replay:
        session.add(
            ExceptionRecord(
                id=event_id,
                trade_id=trade_id,
                source_event_id=event_id,
                category=str(event.payload.get("category", "unknown")),
                description=str(event.payload.get("description", "Synthetic exception")),
                evidence=event.payload,
                status="open",
            )
        )
    elif event.event_type == "settlement.update" and not is_replay:
        outcome = str(event.payload.get("outcome", "pending"))
        session.add(
            SettlementOutcome(
                trade_id=trade_id,
                outcome=outcome,
                reason_code=event.payload.get("reason_code"),
            )
        )

    status_by_type = {
        "trade.execution": "executed",
        "trade.confirmation": "confirmed",
        "settlement.instructions": "instructions_ready",
        "settlement.exception": "exception_open",
    }
    next_status = status_by_type.get(event.event_type) if not is_replay else None
    if event.event_type == "settlement.update" and not is_replay:
        next_status = str(event.payload.get("outcome", "pending"))
    if event.sequence_number > trade.last_event_sequence and next_status:
        trade.status = next_status
        trade.last_event_sequence = event.sequence_number

    session.flush()
    _refresh_simulation_status(session, trade)
    session.flush()
    return True


def _refresh_simulation_status(session: Session, trade: Trade) -> None:
    simulation = session.get(Simulation, trade.simulation_id)
    if simulation is None:
        return
    total_events = (
        session.scalar(
            select(func.count(func.distinct(OutboxEvent.event_id)))
            .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
            .where(Trade.simulation_id == trade.simulation_id)
        )
        or 0
    )
    pending_events = (
        session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
            .where(Trade.simulation_id == trade.simulation_id, OutboxEvent.status == "pending")
        )
        or 0
    )
    dead_letter_events = (
        session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
            .where(Trade.simulation_id == trade.simulation_id, OutboxEvent.status == "dead_letter")
        )
        or 0
    )
    processed_events = (
        session.scalar(
            select(func.count())
            .select_from(TradeEvent)
            .join(Trade, TradeEvent.trade_id == Trade.id)
            .where(Trade.simulation_id == trade.simulation_id)
        )
        or 0
    )

    if dead_letter_events:
        simulation.status = "attention"
    elif pending_events:
        simulation.status = "queued"
    elif processed_events < total_events:
        simulation.status = "processing"
    else:
        simulation.status = "completed"


def event_history(session: Session, trade_id: str) -> list[TradeEvent]:
    """Return business order for a trade's event history."""
    return list(
        session.scalars(
            select(TradeEvent)
            .where(TradeEvent.trade_id == trade_id)
            .order_by(TradeEvent.sequence_number, TradeEvent.occurred_at)
        )
    )
