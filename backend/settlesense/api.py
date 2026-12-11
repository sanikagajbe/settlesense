"""FastAPI endpoints for simulation, trade queries, and exception workflow."""

import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, joinedload

from settlesense.config import settings
from settlesense.database import get_session
from settlesense.models import (
    Counterparty,
    ExceptionRecord,
    InvestigationRecord,
    OutboxEvent,
    RiskPrediction,
    Simulation,
    Trade,
    TradeEvent,
    WorkerHealth,
)
from settlesense.schemas import (
    EventEnvelope,
    EventRead,
    ExceptionRead,
    InvestigationRequest,
    SimulationRequest,
    SimulationResponse,
    TradeRead,
)
from settlesense.simulation import generate_simulation
from settlesense.topics import TOPIC_BY_EVENT_TYPE

app = FastAPI(
    title="SettleSense API",
    version="0.2.0",
    description=(
        "Synthetic securities settlement simulation and analyst decision support. "
        "No real trades or payments are executed."
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)
api = APIRouter(prefix="/api/v1")


@app.middleware("http")
async def require_optional_access_token(request, call_next):
    """Enforce the configured bearer token; health stays public for readiness checks."""
    expected = settings.app_access_token
    if (
        expected
        and request.method != "OPTIONS"
        and request.url.path.startswith("/api/v1/")
        and request.url.path != "/api/v1/health"
    ):
        provided = request.headers.get("authorization", "")
        token = provided.removeprefix("Bearer ") if provided.startswith("Bearer ") else ""
        if not secrets.compare_digest(token, expected):
            return JSONResponse(status_code=401, content={"detail": "Valid access token required"})
    return await call_next(request)


@api.get("/health")
def health(session: Annotated[Session, Depends(get_session)]) -> dict[str, str | bool]:
    """Report API and database readiness; Kafka is checked by the worker process."""
    try:
        session.execute(text("SELECT 1"))
        database_ok = True
        worker = session.get(WorkerHealth, "settlesense-worker")
    except Exception:  # noqa: BLE001 - keep health response safe and concise
        database_ok = False
        worker = None
    if worker is None:
        worker_status = "not_started"
    else:
        heartbeat = worker.last_heartbeat
        if heartbeat.tzinfo is None:
            heartbeat = heartbeat.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - heartbeat).total_seconds()
        worker_status = worker.status if age <= 30 else "stale"
    return {
        "status": "ok" if database_ok else "degraded",
        "database": "ok" if database_ok else "unavailable",
        "kafka_configured": bool(settings.kafka_bootstrap_servers),
        "worker": worker_status,
        "simulation_only": True,
        "authentication_required": bool(settings.app_access_token),
    }


@api.post("/simulations", response_model=SimulationResponse, status_code=202)
def create_simulation(
    request: SimulationRequest, session: Annotated[Session, Depends(get_session)]
) -> SimulationResponse:
    """Create synthetic trades and transactionally enqueue lifecycle events."""
    simulation_id = str(uuid.uuid4())
    try:
        generated = generate_simulation(
            count=request.count,
            seed=request.seed,
            selected_scenarios=request.scenarios,
            as_of_date=request.as_of_date,
            simulation_id=simulation_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    with session.begin():
        known_counterparty_ids = set(session.scalars(select(Counterparty.id)))
        session.add(
            Simulation(
                id=simulation_id,
                seed=request.seed,
                requested_count=request.count,
                as_of_date=generated[0]["as_of_date"],
                status="queued",
            )
        )
        events_queued = 0
        for item in generated:
            trade_values = item["trade"]
            counterparty_id = trade_values["counterparty_id"]
            if counterparty_id not in known_counterparty_ids:
                session.add(
                    Counterparty(
                        id=counterparty_id,
                        name=trade_values["counterparty_name"],
                        region=trade_values["region"],
                    )
                )
                known_counterparty_ids.add(counterparty_id)
            session.add(
                Trade(
                    id=trade_values["id"],
                    simulation_id=simulation_id,
                    counterparty_id=counterparty_id,
                    instrument_type=trade_values["instrument_type"],
                    quantity=trade_values["quantity"],
                    trade_value=trade_values["trade_value"],
                    currency=trade_values["currency"],
                    side=trade_values["side"],
                    executed_at=trade_values["executed_at"],
                    expected_settlement_date=trade_values["expected_settlement_date"],
                    cash_available=trade_values["cash_available"],
                    securities_available=trade_values["securities_available"],
                    scenario=trade_values["scenario"],
                )
            )
            for event in item["events"]:
                message = event.model_dump(mode="json")
                session.add(
                    OutboxEvent(
                        event_id=str(event.event_id),
                        topic=TOPIC_BY_EVENT_TYPE[event.event_type],
                        message=message,
                    )
                )
                events_queued += 1

    return SimulationResponse(
        simulation_id=simulation_id,
        seed=request.seed,
        requested_count=request.count,
        trades_created=len(generated),
        events_queued=events_queued,
        status="queued",
    )


@api.get("/simulations/{simulation_id}")
def read_simulation(simulation_id: str, session: Annotated[Session, Depends(get_session)]) -> dict:
    simulation = session.get(Simulation, simulation_id)
    if simulation is None:
        raise HTTPException(status_code=404, detail="Simulation not found")
    trade_count = (
        session.scalar(
            select(func.count()).select_from(Trade).where(Trade.simulation_id == simulation_id)
        )
        or 0
    )
    event_counts = session.execute(
        select(OutboxEvent.status, func.count())
        .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
        .where(Trade.simulation_id == simulation_id)
        .group_by(OutboxEvent.status)
    ).all()
    total_events = (
        session.scalar(
            select(func.count(func.distinct(OutboxEvent.event_id)))
            .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
            .where(Trade.simulation_id == simulation_id)
        )
        or 0
    )
    persisted_events = (
        session.scalar(
            select(func.count())
            .select_from(TradeEvent)
            .join(Trade, TradeEvent.trade_id == Trade.id)
            .where(Trade.simulation_id == simulation_id)
        )
        or 0
    )
    state_counts = {status: count for status, count in event_counts}
    if state_counts.get("dead_letter", 0):
        progress_status = "attention"
    elif state_counts.get("pending", 0):
        progress_status = "queued"
    elif persisted_events < total_events:
        progress_status = "processing"
    else:
        progress_status = "completed"
    return {
        "simulation_id": simulation.id,
        "seed": simulation.seed,
        "status": progress_status,
        "trades_created": trade_count,
        "events": state_counts,
        "events_persisted": persisted_events,
        "events_expected": total_events,
    }


@api.get("/trades", response_model=list[TradeRead])
def list_trades(
    session: Annotated[Session, Depends(get_session)],
    search: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[TradeRead]:
    statement = select(Trade).options(joinedload(Trade.counterparty))
    if status:
        statement = statement.where(Trade.status == status)
    if search:
        statement = statement.where(
            (Trade.id.ilike(f"%{search}%")) | (Trade.counterparty_id.ilike(f"%{search}%"))
        )
    trades = session.scalars(
        statement.order_by(Trade.executed_at.desc()).offset(offset).limit(limit)
    ).all()
    return [TradeRead(**_trade_payload(trade)) for trade in trades]


def _trade_payload(trade: Trade) -> dict:
    return {
        "id": trade.id,
        "counterparty_id": trade.counterparty_id,
        "counterparty_name": trade.counterparty.name,
        "instrument_type": trade.instrument_type,
        "quantity": trade.quantity,
        "trade_value": trade.trade_value,
        "currency": trade.currency,
        "side": trade.side,
        "executed_at": trade.executed_at,
        "expected_settlement_date": trade.expected_settlement_date,
        "cash_available": trade.cash_available,
        "securities_available": trade.securities_available,
        "status": trade.status,
        "scenario": trade.scenario,
    }


@api.get("/trades/{trade_id}", response_model=TradeRead)
def read_trade(trade_id: str, session: Annotated[Session, Depends(get_session)]) -> TradeRead:
    trade = session.scalar(
        select(Trade).options(joinedload(Trade.counterparty)).where(Trade.id == trade_id)
    )
    if trade is None:
        raise HTTPException(status_code=404, detail="Trade not found")
    return TradeRead(**_trade_payload(trade))


@api.post("/trades/{trade_id}/risk-predictions", status_code=201)
def create_risk_prediction(
    trade_id: str,
    session: Annotated[Session, Depends(get_session)],
    stage: str = Query(
        default="pre_settlement", pattern="^(confirmation|instructions|pre_settlement)$"
    ),
) -> dict:
    """Score one trade with the selected synthetic model and persist its SHAP explanation."""
    try:
        from settlesense.intelligence.inference import predict_trade_risk

        return predict_trade_risk(session, trade_id, stage)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModuleNotFoundError as error:
        raise HTTPException(
            status_code=503,
            detail="Install the optional ML dependencies and train the risk artifacts first",
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@api.get("/trades/{trade_id}/risk-predictions")
def list_risk_predictions(
    trade_id: str,
    session: Annotated[Session, Depends(get_session)],
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    """Read recent persisted stage scores for a trade."""
    if session.get(Trade, trade_id) is None:
        raise HTTPException(status_code=404, detail="Trade not found")
    rows = session.scalars(
        select(RiskPrediction)
        .where(RiskPrediction.trade_id == trade_id)
        .order_by(RiskPrediction.predicted_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "trade_id": row.trade_id,
            "prediction_stage": row.prediction_stage,
            "probability": float(row.probability),
            "risk_category": row.risk_category,
            "model_version": row.model_version,
            "explanation": row.explanation,
            "predicted_at": row.predicted_at,
            "synthetic_only": True,
        }
        for row in rows
    ]


@api.get("/trades/{trade_id}/events", response_model=list[EventRead])
def list_trade_events(
    trade_id: str, session: Annotated[Session, Depends(get_session)]
) -> list[EventRead]:
    if session.get(Trade, trade_id) is None:
        raise HTTPException(status_code=404, detail="Trade not found")
    rows = session.scalars(
        select(TradeEvent)
        .where(TradeEvent.trade_id == trade_id)
        .order_by(TradeEvent.sequence_number, TradeEvent.occurred_at)
    ).all()
    return [EventRead.model_validate(row, from_attributes=True) for row in rows]


@api.get("/counterparties/{counterparty_id}")
def read_counterparty(
    counterparty_id: str, session: Annotated[Session, Depends(get_session)]
) -> dict:
    counterparty = session.get(Counterparty, counterparty_id)
    if counterparty is None:
        raise HTTPException(status_code=404, detail="Counterparty not found")
    trade_count = (
        session.scalar(
            select(func.count()).select_from(Trade).where(Trade.counterparty_id == counterparty_id)
        )
        or 0
    )
    return {
        "id": counterparty.id,
        "name": counterparty.name,
        "region": counterparty.region,
        "trade_count": trade_count,
        "simulation_only": True,
    }


@api.get("/exceptions", response_model=list[ExceptionRead])
def list_exceptions(
    session: Annotated[Session, Depends(get_session)],
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ExceptionRead]:
    statement = select(ExceptionRecord)
    if status:
        statement = statement.where(ExceptionRecord.status == status)
    rows = session.scalars(
        statement.order_by(ExceptionRecord.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return [ExceptionRead.model_validate(row, from_attributes=True) for row in rows]


@api.get("/exceptions/{exception_id}")
def read_exception(exception_id: str, session: Annotated[Session, Depends(get_session)]) -> dict:
    exception = session.get(ExceptionRecord, exception_id)
    if exception is None:
        raise HTTPException(status_code=404, detail="Exception not found")
    history = session.scalars(
        select(InvestigationRecord)
        .where(InvestigationRecord.exception_id == exception_id)
        .order_by(InvestigationRecord.created_at)
    ).all()
    return {
        "id": exception.id,
        "trade_id": exception.trade_id,
        "category": exception.category,
        "description": exception.description,
        "evidence": exception.evidence,
        "status": exception.status,
        "created_at": exception.created_at,
        "investigations": [
            {
                "action": row.action,
                "note": row.note,
                "actor": row.actor,
                "created_at": row.created_at,
            }
            for row in history
        ],
    }


@api.post("/exceptions/{exception_id}/investigations", status_code=201)
def create_investigation(
    exception_id: str,
    request: InvestigationRequest,
    session: Annotated[Session, Depends(get_session)],
) -> dict:
    exception = session.get(ExceptionRecord, exception_id)
    if exception is None:
        raise HTTPException(status_code=404, detail="Exception not found")
    exception.status = (
        "resolved"
        if request.action == "resolved"
        else ("open" if request.action == "reopened" else "reviewed")
    )
    record = InvestigationRecord(
        exception_id=exception_id,
        action=request.action,
        note=request.note,
        actor=request.actor,
    )
    session.add(record)
    session.flush()
    result = {
        "id": record.id,
        "exception_id": exception_id,
        "action": record.action,
        "status": exception.status,
        "created_at": record.created_at,
    }
    session.commit()
    return result


@api.post("/events/{event_id}/replay", status_code=202)
def replay_event(event_id: str, session: Annotated[Session, Depends(get_session)]) -> dict:
    original = session.get(TradeEvent, event_id)
    if original is None:
        raise HTTPException(status_code=404, detail="Persisted event not found")
    replay = EventEnvelope(
        event_id=str(uuid.uuid4()),
        trade_id=original.trade_id,
        event_type=original.event_type,
        schema_version=original.schema_version,
        sequence_number=original.sequence_number,
        occurred_at=original.occurred_at,
        correlation_id=original.correlation_id,
        payload=original.payload,
        replay_of=original.event_id,
    )
    session.add(
        OutboxEvent(
            event_id=str(replay.event_id),
            topic=TOPIC_BY_EVENT_TYPE[replay.event_type],
            message=replay.model_dump(mode="json"),
        )
    )
    session.commit()
    return {"event_id": str(replay.event_id), "replay_of": event_id, "status": "queued"}


app.include_router(api)
