"""Output contract for structured exception assistance."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExtractedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty: str
    instrument: str
    currency: str
    trade_value: str
    available_cash: str
    available_securities: str
    settlement_date: str


class ExceptionInterpretation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "insufficient_cash",
        "insufficient_securities",
        "instruction_mismatch",
        "counterparty_delay",
    ]
    summary: str = Field(min_length=1, max_length=240)
    extracted: ExtractedEvidence
    investigation_steps: list[str] = Field(min_length=1, max_length=5)
