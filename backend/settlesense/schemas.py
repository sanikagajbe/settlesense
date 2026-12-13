"""Validated API and event schemas."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SimulationRequest(BaseModel):
    count: int = Field(default=25, ge=1, le=1000)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    scenarios: list[str] | None = None
    as_of_date: date | None = None


class SimulationResponse(BaseModel):
    simulation_id: str
    seed: int
    requested_count: int
    trades_created: int
    events_queued: int
    status: str


class EventEnvelope(BaseModel):
    event_id: UUID
    trade_id: UUID
    event_type: Literal[
        "trade.execution",
        "trade.confirmation",
        "settlement.instructions",
        "settlement.update",
        "risk.alert",
        "settlement.exception",
    ]
    schema_version: int = Field(default=1, ge=1)
    sequence_number: int = Field(ge=1)
    occurred_at: datetime
    correlation_id: UUID
    payload: dict[str, Any] = Field(default_factory=dict)
    replay_of: UUID | None = None

    @model_validator(mode="after")
    def validate_instruction_version(self) -> "EventEnvelope":
        """Reject malformed instruction versions before the worker touches the database."""
        if self.event_type == "settlement.instructions":
            version = self.payload.get("version", 1)
            if type(version) is not int or version < 1:
                raise ValueError("instruction payload version must be a positive integer")
        return self


class TradeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    counterparty_id: str
    counterparty_name: str
    instrument_type: str
    quantity: Decimal
    trade_value: Decimal
    currency: str
    side: str
    executed_at: datetime
    expected_settlement_date: date
    cash_available: Decimal
    securities_available: Decimal
    status: str
    scenario: str


class EventRead(BaseModel):
    event_id: str
    trade_id: str
    event_type: str
    sequence_number: int
    occurred_at: datetime
    received_at: datetime
    correlation_id: str
    payload: dict[str, Any]
    replay_of: str | None


class ExceptionRead(BaseModel):
    id: str
    trade_id: str
    category: str
    description: str
    evidence: dict[str, Any]
    status: str
    created_at: datetime


class InvestigationRequest(BaseModel):
    action: Literal["reviewed", "resolved", "reopened"]
    note: str | None = Field(default=None, max_length=2000)
    actor: str = Field(default="synthetic-analyst", min_length=1, max_length=120)
