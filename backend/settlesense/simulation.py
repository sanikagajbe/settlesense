"""Seeded synthetic securities trade and lifecycle event generation."""

import random
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from settlesense.schemas import EventEnvelope

SCENARIO_WEIGHTS = {
    "successful": 0.72,
    "insufficient_cash": 0.08,
    "insufficient_securities": 0.07,
    "instruction_mismatch": 0.06,
    "counterparty_delay": 0.04,
    "duplicate_event": 0.01,
    "out_of_order": 0.01,
    "corrected_instruction": 0.01,
}
INSTRUMENTS = ["equity", "government_bond", "corporate_bond", "etf"]
CURRENCIES = ["USD", "EUR", "GBP"]
COUNTERPARTIES = [
    ("Northstar Securities", "North America"),
    ("Meridian Capital", "Europe"),
    ("Harborview Markets", "North America"),
    ("Pinecrest Investments", "Asia Pacific"),
    ("Cedarstone Partners", "Europe"),
]


def next_business_day(trade_date: date) -> date:
    """Return the next weekday; this synthetic calendar ignores market holidays."""
    settlement_date = trade_date + timedelta(days=1)
    while settlement_date.weekday() >= 5:
        settlement_date += timedelta(days=1)
    return settlement_date


def _event(
    trade_id: str,
    correlation_id: str,
    sequence: int,
    event_type: str,
    occurred_at: datetime,
    payload: dict[str, Any],
) -> EventEnvelope:
    return EventEnvelope(
        event_id=str(uuid.uuid5(uuid.NAMESPACE_OID, f"{trade_id}:{sequence}:{event_type}")),
        trade_id=trade_id,
        event_type=event_type,
        sequence_number=sequence,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        payload=payload,
    )


def generate_simulation(
    *,
    count: int,
    seed: int,
    selected_scenarios: list[str] | None = None,
    as_of_date: date | None = None,
    simulation_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build synthetic trade records and their ordered or deliberately delayed events."""
    rng = random.Random(seed)
    scenario_names = selected_scenarios or list(SCENARIO_WEIGHTS)
    unknown_scenarios = set(scenario_names) - SCENARIO_WEIGHTS.keys()
    if not scenario_names or unknown_scenarios:
        raise ValueError(f"Unknown or empty scenario selection: {sorted(unknown_scenarios)}")

    generated: list[dict[str, Any]] = []
    anchor_date = as_of_date or datetime.now(timezone.utc).date()
    trade_namespace = simulation_id or f"seed:{seed}"
    counterparties = [
        (str(uuid.uuid5(uuid.NAMESPACE_DNS, f"settlesense:{name}")), name, region)
        for name, region in COUNTERPARTIES
    ]

    for index in range(count):
        trade_id = str(uuid.uuid5(uuid.NAMESPACE_OID, f"settlesense:{trade_namespace}:{index}"))
        correlation_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"settlesense:simulation:{trade_namespace}")
        )
        counterparty_id, counterparty_name, region = rng.choice(counterparties)
        scenario = rng.choices(
            scenario_names,
            weights=[SCENARIO_WEIGHTS[name] for name in scenario_names],
            k=1,
        )[0]
        trade_date = anchor_date - timedelta(days=rng.randint(0, 3))
        while trade_date.weekday() >= 5:
            trade_date -= timedelta(days=1)
        settlement_date = next_business_day(trade_date)
        executed_at = datetime.combine(trade_date, time(10, 0), tzinfo=timezone.utc)
        settlement_time = datetime.combine(settlement_date, time(15, 0), tzinfo=timezone.utc)
        currency = rng.choice(CURRENCIES)
        side = rng.choice(["buy", "sell"])
        value = Decimal(rng.randrange(25_000, 5_000_000)).quantize(Decimal("0.01"))
        cash_available = value if scenario != "insufficient_cash" else value * Decimal("0.35")
        units = Decimal(rng.randrange(100, 25_000)).quantize(Decimal("0.0001"))
        securities_available = (
            units if scenario != "insufficient_securities" else units * Decimal("0.25")
        )
        instruction_matched = scenario not in {"instruction_mismatch", "corrected_instruction"}
        instructions = {
            "version": 1,
            "quantity": str(units),
            "settlement_date": settlement_date.isoformat(),
            "securities_account": f"SEC-{counterparty_id[:8]}",
            "cash_account": f"CASH-{currency}-{counterparty_id[:6]}",
            "place_of_settlement": "SIM-CSD-01",
            "matched": instruction_matched,
        }
        common_payload = {
            "instrument_type": rng.choice(INSTRUMENTS),
            "quantity": str(units),
            "trade_value": str(value),
            "currency": currency,
            "side": side,
            "counterparty_id": counterparty_id,
        }

        events = [
            _event(trade_id, correlation_id, 1, "trade.execution", executed_at, common_payload),
            _event(
                trade_id,
                correlation_id,
                2,
                "trade.confirmation",
                executed_at + timedelta(minutes=2),
                {"confirmed": True},
            ),
            _event(
                trade_id,
                correlation_id,
                3,
                "settlement.instructions",
                executed_at + timedelta(minutes=5),
                instructions,
            ),
        ]

        if scenario in {"insufficient_cash", "insufficient_securities", "instruction_mismatch"}:
            category = scenario
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    4,
                    "settlement.exception",
                    executed_at + timedelta(hours=2),
                    {"category": category, "description": category.replace("_", " ").title()},
                )
            )
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    5,
                    "settlement.update",
                    settlement_time,
                    {"outcome": "failed", "reason_code": category},
                )
            )
            outcome, reason = "failed", category
        elif scenario == "counterparty_delay":
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    4,
                    "settlement.exception",
                    settlement_time,
                    {
                        "category": "counterparty_delay",
                        "description": "Counterparty confirmation is delayed",
                    },
                )
            )
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    5,
                    "settlement.update",
                    settlement_time + timedelta(minutes=30),
                    {"outcome": "delayed", "reason_code": "counterparty_delay"},
                )
            )
            outcome, reason = "delayed", "counterparty_delay"
        else:
            update_sequence = 4
            if scenario == "corrected_instruction":
                events.append(
                    _event(
                        trade_id,
                        correlation_id,
                        4,
                        "settlement.exception",
                        executed_at + timedelta(minutes=20),
                        {
                            "category": "instruction_mismatch",
                            "description": "Instruction mismatch corrected in simulation",
                        },
                    )
                )
                events.append(
                    _event(
                        trade_id,
                        correlation_id,
                        5,
                        "settlement.instructions",
                        executed_at + timedelta(hours=1),
                        {**instructions, "version": 2, "matched": True},
                    )
                )
                update_sequence = 6
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    update_sequence,
                    "settlement.update",
                    settlement_time,
                    {"outcome": "settled", "reason_code": None},
                )
            )
            outcome, reason = "settled", None

        if scenario == "duplicate_event":
            duplicate = events[1].model_copy()
            events.insert(2, duplicate)
        elif scenario == "out_of_order":
            events[1], events[2] = events[2], events[1]

        generated.append(
            {
                "as_of_date": anchor_date,
                "trade": {
                    "id": trade_id,
                    "counterparty_id": counterparty_id,
                    "counterparty_name": counterparty_name,
                    "region": region,
                    "instrument_type": common_payload["instrument_type"],
                    "quantity": units,
                    "trade_value": value,
                    "currency": currency,
                    "side": side,
                    "executed_at": executed_at,
                    "expected_settlement_date": settlement_date,
                    "cash_available": cash_available,
                    "securities_available": securities_available,
                    "scenario": scenario,
                },
                "instructions": instructions,
                "events": events,
                "outcome": outcome,
                "reason": reason,
            }
        )
    return generated
