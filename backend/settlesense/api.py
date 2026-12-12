"""FastAPI endpoints for simulation, trade queries, and exception workflow."""

import os
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import case, func, select, text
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


@api.get("/dashboard/summary")
def dashboard_summary(session: Annotated[Session, Depends(get_session)]) -> dict:
    """Aggregate dashboard KPIs across the complete persisted synthetic dataset."""
    trade_status = dict(
        session.execute(select(Trade.status, func.count()).group_by(Trade.status)).all()
    )
    risk_distribution = dict(
        session.execute(
            select(RiskPrediction.risk_category, func.count()).group_by(
                RiskPrediction.risk_category
            )
        ).all()
    )
    exception_distribution = dict(
        session.execute(
            select(ExceptionRecord.category, func.count()).group_by(ExceptionRecord.category)
        ).all()
    )
    currency_totals = session.execute(
        select(Trade.currency, func.sum(Trade.trade_value), func.count())
        .group_by(Trade.currency)
        .order_by(Trade.currency)
    ).all()
    return {
        "trades_total": sum(trade_status.values()),
        "settled": trade_status.get("settled", 0),
        "failed": trade_status.get("failed", 0),
        "pending": sum(
            count for status, count in trade_status.items() if status not in {"settled", "failed"}
        ),
        "open_exceptions": session.scalar(
            select(func.count())
            .select_from(ExceptionRecord)
            .where(ExceptionRecord.status == "open")
        )
        or 0,
        "risk_distribution": risk_distribution,
        "status_distribution": trade_status,
        "exception_distribution": exception_distribution,
        "notional_by_currency": {
            currency: float(total or 0) for currency, total, _ in currency_totals
        },
        "trade_count_by_currency": {currency: count for currency, _, count in currency_totals},
        "high_risk_predictions": risk_distribution.get("high", 0),
        "simulation_only": True,
    }


@api.get("/monitoring/summary")
def monitoring_summary(session: Annotated[Session, Depends(get_session)]) -> dict:
    """Expose safe operational counters without returning raw infrastructure errors."""
    try:
        session.execute(text("SELECT 1"))
        database_status = "ok"
    except Exception:  # noqa: BLE001 - report availability without exposing driver details
        database_status = "unavailable"

    worker = session.get(WorkerHealth, "settlesense-worker")
    worker_status = "not_started"
    heartbeat_at = None
    processed_events = 0
    worker_has_error = False
    if worker is not None:
        heartbeat = worker.last_heartbeat
        if heartbeat.tzinfo is None:
            heartbeat = heartbeat.replace(tzinfo=timezone.utc)
        heartbeat_at = heartbeat.isoformat()
        age_seconds = (datetime.now(timezone.utc) - heartbeat).total_seconds()
        worker_status = worker.status if age_seconds <= 30 else "stale"
        processed_events = worker.processed_events
        worker_has_error = bool(worker.last_error)

    outbox_by_status = dict(
        session.execute(select(OutboxEvent.status, func.count()).group_by(OutboxEvent.status)).all()
    )
    publish_errors = (
        session.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.last_error.is_not(None))
        )
        or 0
    )
    artifact_dir = Path(__file__).resolve().parents[2] / "ml" / "artifacts" / "risk"
    prediction_artifacts = {
        stage: (artifact_dir / f"{stage}.joblib").is_file()
        for stage in ("confirmation", "instructions", "pre_settlement")
    }
    return {
        "database": database_status,
        "worker": worker_status,
        "worker_last_heartbeat": heartbeat_at,
        "worker_processed_events": processed_events,
        "worker_has_error": worker_has_error,
        "kafka_configured": bool(settings.kafka_bootstrap_servers),
        "outbox": {
            "pending": outbox_by_status.get("pending", 0),
            "published": outbox_by_status.get("published", 0),
            "dead_letter": outbox_by_status.get("dead_letter", 0),
            "publish_errors_recorded": publish_errors,
        },
        "prediction_artifacts": prediction_artifacts,
        "simulation_only": True,
    }


@api.get("/counterparties")
def list_counterparties(
    session: Annotated[Session, Depends(get_session)],
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[dict]:
    """List synthetic counterparties with aggregate settlement indicators."""
    rows = session.execute(
        select(
            Counterparty.id,
            Counterparty.name,
            Counterparty.region,
            func.count(Trade.id).label("trade_count"),
            func.sum(case((Trade.status == "settled", 1), else_=0)).label("settled_count"),
            func.sum(case((Trade.status == "failed", 1), else_=0)).label("failed_count"),
        )
        .outerjoin(Trade, Trade.counterparty_id == Counterparty.id)
        .group_by(Counterparty.id, Counterparty.name, Counterparty.region)
        .order_by(func.count(Trade.id).desc(), Counterparty.name)
        .offset(offset)
        .limit(limit)
    ).all()
    open_exceptions = dict(
        session.execute(
            select(Trade.counterparty_id, func.count(ExceptionRecord.id))
            .join(ExceptionRecord, ExceptionRecord.trade_id == Trade.id)
            .where(ExceptionRecord.status == "open")
            .group_by(Trade.counterparty_id)
        ).all()
    )
    return [
        {
            "id": row.id,
            "name": row.name,
            "region": row.region,
            "trade_count": row.trade_count,
            "settled_count": row.settled_count or 0,
            "failed_count": row.failed_count or 0,
            "open_exceptions": open_exceptions.get(row.id, 0),
            "settlement_rate": round((row.settled_count or 0) / row.trade_count, 4)
            if row.trade_count
            else None,
            "simulation_only": True,
        }
        for row in rows
    ]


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


@api.get("/trades/page")
def page_trades(
    session: Annotated[Session, Depends(get_session)],
    search: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, max_length=32),
    instrument: str | None = Query(default=None, max_length=40),
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    side: str | None = Query(default=None, max_length=4),
    sort: str = Query(
        default="newest",
        pattern="^(newest|oldest|value_high|value_low|settlement_soon|settlement_latest|counterparty)$",
    ),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """Return a fully filtered, sorted database page plus its exact total count."""
    statement = select(Trade).join(Counterparty).options(joinedload(Trade.counterparty))
    count_statement = select(func.count()).select_from(Trade).join(Counterparty)
    filters = []
    if search:
        needle = f"%{search}%"
        filters.append(
            (Trade.id.ilike(needle))
            | (Trade.counterparty_id.ilike(needle))
            | (Counterparty.name.ilike(needle))
            | (Trade.instrument_type.ilike(needle))
            | (Trade.currency.ilike(needle))
        )
    if status:
        filters.append(Trade.status == status)
    if instrument:
        filters.append(Trade.instrument_type == instrument)
    if currency:
        filters.append(Trade.currency == currency.upper())
    if side:
        filters.append(Trade.side == side.upper())
    if filters:
        statement = statement.where(*filters)
        count_statement = count_statement.where(*filters)
    ordering = {
        "newest": (Trade.executed_at.desc(), Trade.id),
        "oldest": (Trade.executed_at, Trade.id),
        "value_high": (Trade.trade_value.desc(), Trade.id),
        "value_low": (Trade.trade_value, Trade.id),
        "settlement_soon": (Trade.expected_settlement_date, Trade.id),
        "settlement_latest": (Trade.expected_settlement_date.desc(), Trade.id),
        "counterparty": (Counterparty.name, Trade.id),
    }[sort]
    rows = session.scalars(statement.order_by(*ordering).offset(offset).limit(limit)).all()
    return {
        "items": [TradeRead(**_trade_payload(trade)).model_dump(mode="json") for trade in rows],
        "total": session.scalar(count_statement) or 0,
        "limit": limit,
        "offset": offset,
    }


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


@api.get("/counterparties/{counterparty_id}/trades", response_model=list[TradeRead])
def list_counterparty_trades(
    counterparty_id: str,
    session: Annotated[Session, Depends(get_session)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[TradeRead]:
    """List recent synthetic trades associated with one counterparty."""
    if session.get(Counterparty, counterparty_id) is None:
        raise HTTPException(status_code=404, detail="Counterparty not found")
    rows = session.scalars(
        select(Trade)
        .options(joinedload(Trade.counterparty))
        .where(Trade.counterparty_id == counterparty_id)
        .order_by(Trade.executed_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [TradeRead(**_trade_payload(trade)) for trade in rows]


@api.get("/counterparties/{counterparty_id}/relationships")
def counterparty_relationships(
    counterparty_id: str, session: Annotated[Session, Depends(get_session)]
) -> dict:
    """Show counterparties connected through shared synthetic instrument/currency activity."""
    counterparty = session.get(Counterparty, counterparty_id)
    if counterparty is None:
        raise HTTPException(status_code=404, detail="Counterparty not found")
    rows = session.execute(
        select(
            Trade.counterparty_id,
            Counterparty.name,
            Counterparty.region,
            Trade.instrument_type,
            Trade.currency,
        ).join(Counterparty, Counterparty.id == Trade.counterparty_id)
    ).all()
    activity: dict[str, dict] = {}
    for row in rows:
        item = activity.setdefault(
            row.counterparty_id,
            {"name": row.name, "region": row.region, "instruments": set(), "currencies": set()},
        )
        item["instruments"].add(row.instrument_type)
        item["currencies"].add(row.currency)
    selected = activity.get(counterparty_id, {"instruments": set(), "currencies": set()})
    related = []
    for related_id, item in activity.items():
        if related_id == counterparty_id:
            continue
        shared_instruments = sorted(selected["instruments"] & item["instruments"])
        shared_currencies = sorted(selected["currencies"] & item["currencies"])
        if shared_instruments or shared_currencies:
            related.append(
                {
                    "id": related_id,
                    "name": item["name"],
                    "region": item["region"],
                    "shared_instruments": shared_instruments,
                    "shared_currencies": shared_currencies,
                }
            )
    related.sort(key=lambda item: (item["name"], item["id"]))
    return {
        "counterparty_id": counterparty_id,
        "relationships": related,
        "relationship_basis": (
            "Shared synthetic instruments or currencies only; not a real exposure network."
        ),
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
