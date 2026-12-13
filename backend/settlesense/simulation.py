"""Seeded synthetic securities trade and lifecycle event generation."""

import random
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from math import exp, log10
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
RELIABILITY_EPOCH = date(2020, 1, 6)
RELIABILITY_BASE_MIN = 0.72
RELIABILITY_BASE_SPAN = 0.22
RELIABILITY_QUARTERLY_DRIFT_SD = 0.025
OUTCOME_NOISE_SD = 0.55
VALUE_PRESSURE_LOG_MIN = 4.4
VALUE_PRESSURE_LOG_SPAN = 2.3
DEADLINE_REFERENCE_HOURS = 72.0
RELIABILITY_CLIP_MIN = 0.55
RELIABILITY_CLIP_MAX = 0.99
FAILURE_LOG_ODDS = {
    "intercept": -3.2,
    "cash_shortfall": 1.8,
    "securities_shortfall": 1.8,
    "instruction_mismatch": 1.4,
    "counterparty_unreliability": 2.0,
    "trade_value": 0.25,
    "deadline_pressure": 0.45,
    "shortfall_deadline_interaction": 0.8,
    "mismatch_unreliability_interaction": 0.7,
    "counterparty_delay_scenario": 0.8,
}
DELAY_LOG_ODDS = {
    "intercept": -1.8,
    "counterparty_unreliability": 2.0,
    "deadline_pressure": 1.1,
    "instruction_mismatch": 0.7,
}


@lru_cache(maxsize=100_000)
def _counterparty_reliability(seed: int, counterparty_id: str, observed_on: date) -> float:
    """Return a hidden, seeded reliability state with a small quarterly random walk."""
    base_rng = random.Random(f"settlesense:{seed}:{counterparty_id}:base")
    reliability = RELIABILITY_BASE_MIN + RELIABILITY_BASE_SPAN * base_rng.random()
    quarter = (observed_on - RELIABILITY_EPOCH).days // 91
    if quarter >= 0:
        shocks = range(1, quarter + 1)
        direction = 1.0
    else:
        shocks = range(0, quarter, -1)
        direction = -1.0
    for period in shocks:
        shock_rng = random.Random(f"settlesense:{seed}:{counterparty_id}:quarter:{period}")
        reliability += direction * shock_rng.gauss(0.0, RELIABILITY_QUARTERLY_DRIFT_SD)
    return max(RELIABILITY_CLIP_MIN, min(RELIABILITY_CLIP_MAX, reliability))


def _logistic(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + exp(-value))
    exp_value = exp(value)
    return exp_value / (1.0 + exp_value)


def _failure_probability(
    *,
    trade_value: Decimal,
    quantity: Decimal,
    cash_available: Decimal,
    securities_available: Decimal,
    instruction_matched: bool,
    counterparty_reliability: float,
    execution_at: datetime,
    settlement_at: datetime,
    counterparty_delay: bool,
    noise: float,
) -> tuple[float, float]:
    """Transparent synthetic hazard; coefficients are assumptions, not fitted facts."""
    value = float(trade_value)
    cash_shortfall = max(0.0, 1.0 - float(cash_available) / value)
    securities_shortfall = max(0.0, 1.0 - float(securities_available) / float(quantity))
    mismatch = float(not instruction_matched)
    unreliability = 1.0 - counterparty_reliability
    time_to_settlement_hours = (settlement_at - execution_at).total_seconds() / 3600.0
    deadline_pressure = max(
        0.0, min(1.0, 1.0 - time_to_settlement_hours / DEADLINE_REFERENCE_HOURS)
    )
    value_pressure = max(
        0.0,
        min(1.0, (log10(value) - VALUE_PRESSURE_LOG_MIN) / VALUE_PRESSURE_LOG_SPAN),
    )

    log_odds = (
        FAILURE_LOG_ODDS["intercept"]
        + FAILURE_LOG_ODDS["cash_shortfall"] * cash_shortfall
        + FAILURE_LOG_ODDS["securities_shortfall"] * securities_shortfall
        + FAILURE_LOG_ODDS["instruction_mismatch"] * mismatch
        + FAILURE_LOG_ODDS["counterparty_unreliability"] * unreliability
        + FAILURE_LOG_ODDS["trade_value"] * value_pressure
        + FAILURE_LOG_ODDS["deadline_pressure"] * deadline_pressure
        + FAILURE_LOG_ODDS["shortfall_deadline_interaction"]
        * (cash_shortfall + securities_shortfall)
        * deadline_pressure
        + FAILURE_LOG_ODDS["mismatch_unreliability_interaction"] * mismatch * unreliability
        + FAILURE_LOG_ODDS["counterparty_delay_scenario"] * float(counterparty_delay)
        + noise
    )
    failure_probability = _logistic(log_odds)
    delay_probability = _logistic(
        DELAY_LOG_ODDS["intercept"]
        + DELAY_LOG_ODDS["counterparty_unreliability"] * unreliability
        + DELAY_LOG_ODDS["deadline_pressure"] * deadline_pressure
        + DELAY_LOG_ODDS["instruction_mismatch"] * mismatch
    )
    return failure_probability, delay_probability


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
    reliability_seed: int | None = None,
) -> list[dict[str, Any]]:
    """Build seeded synthetic trades with probabilistic outcomes and lifecycle events."""
    rng = random.Random(seed)
    environment_seed = seed if reliability_seed is None else reliability_seed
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

        reliability = _counterparty_reliability(environment_seed, counterparty_id, trade_date)
        failure_probability, delay_probability = _failure_probability(
            trade_value=value,
            quantity=units,
            cash_available=cash_available,
            securities_available=securities_available,
            instruction_matched=instruction_matched,
            counterparty_reliability=reliability,
            execution_at=executed_at,
            settlement_at=settlement_time,
            counterparty_delay=scenario == "counterparty_delay",
            noise=rng.gauss(0.0, OUTCOME_NOISE_SD),
        )
        failed = rng.random() < failure_probability
        if failed:
            outcome = "delayed" if rng.random() < delay_probability else "failed"
        else:
            outcome = "settled"

        condition_category = {
            "insufficient_cash": "insufficient_cash",
            "insufficient_securities": "insufficient_securities",
            "instruction_mismatch": "instruction_mismatch",
            "corrected_instruction": "instruction_mismatch",
            "counterparty_delay": "counterparty_delay",
        }.get(scenario)
        reason = condition_category if outcome != "settled" else None
        if outcome != "settled" and condition_category is None:
            reason = "counterparty_delay" if outcome == "delayed" else "synthetic_operational_risk"
        if condition_category is not None:
            exception_category = condition_category
        elif outcome != "settled":
            exception_category = reason
        else:
            exception_category = None

        if exception_category is not None:
            exception_at = (
                settlement_time
                if condition_category is None
                else executed_at + timedelta(minutes=20)
            )
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    4,
                    "settlement.exception",
                    exception_at,
                    {
                        "category": exception_category,
                        "description": exception_category.replace("_", " ").title(),
                    },
                )
            )

        update_sequence = 4 + int(exception_category is not None)
        update_time = settlement_time
        if scenario in {"instruction_mismatch", "corrected_instruction"} and outcome == "settled":
            events.append(
                _event(
                    trade_id,
                    correlation_id,
                    update_sequence,
                    "settlement.instructions",
                    executed_at + timedelta(hours=1),
                    {**instructions, "version": 2, "matched": True},
                )
            )
            update_sequence += 1
        if outcome == "delayed":
            update_time += timedelta(minutes=30)
        events.append(
            _event(
                trade_id,
                correlation_id,
                update_sequence,
                "settlement.update",
                update_time,
                {
                    "outcome": outcome,
                    "reason_code": reason,
                    "cash_cured_by_deadline": (cash_available < value and outcome == "settled"),
                    "securities_cured_by_deadline": (
                        securities_available < units and outcome == "settled"
                    ),
                    "instructions_corrected_by_deadline": (
                        not instruction_matched and outcome == "settled"
                    ),
                    "synthetic_only": True,
                },
            )
        )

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
