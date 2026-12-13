from datetime import date, datetime, timezone
from decimal import Decimal

from settlesense.intelligence.features import feature_columns
from settlesense.simulation import (
    _counterparty_reliability,
    _failure_probability,
    generate_simulation,
)


def test_shortfalls_deadline_value_and_mismatch_raise_failure_probability() -> None:
    common = {
        "trade_value": Decimal("100000"),
        "quantity": Decimal("1000"),
        "cash_available": Decimal("100000"),
        "securities_available": Decimal("1000"),
        "instruction_matched": True,
        "counterparty_reliability": 0.9,
        "execution_at": datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
        "settlement_at": datetime(2026, 12, 2, 15, tzinfo=timezone.utc),
        "counterparty_delay": False,
        "noise": 0.0,
    }
    baseline, _ = _failure_probability(**common)
    cash_short, _ = _failure_probability(**{**common, "cash_available": Decimal("35000")})
    securities_short, _ = _failure_probability(**{**common, "securities_available": Decimal("250")})
    mismatch, _ = _failure_probability(**{**common, "instruction_matched": False})
    shorter_deadline, _ = _failure_probability(
        **{**common, "settlement_at": datetime(2026, 12, 1, 16, tzinfo=timezone.utc)}
    )
    higher_value, _ = _failure_probability(**{**common, "trade_value": Decimal("4000000")})
    unreliable, _ = _failure_probability(**{**common, "counterparty_reliability": 0.6})
    normal_deadline_shortfall, _ = _failure_probability(
        **{**common, "cash_available": Decimal("35000")}
    )
    pressured_cash_shortfall, _ = _failure_probability(
        **{
            **common,
            "cash_available": Decimal("35000"),
            "settlement_at": datetime(2026, 12, 1, 16, tzinfo=timezone.utc),
        }
    )
    pressured_baseline, _ = _failure_probability(
        **{
            **common,
            "settlement_at": datetime(2026, 12, 1, 16, tzinfo=timezone.utc),
        }
    )

    assert cash_short > baseline
    assert securities_short > baseline
    assert mismatch > baseline
    assert shorter_deadline > baseline
    assert higher_value > baseline
    assert unreliable > baseline
    assert (pressured_cash_shortfall - pressured_baseline) > (normal_deadline_shortfall - baseline)


def test_seeded_generator_allows_recovery_and_fully_funded_failures() -> None:
    as_of_date = date(2026, 12, 1)
    funded = generate_simulation(
        count=800,
        seed=42,
        selected_scenarios=["successful"],
        as_of_date=as_of_date,
    )
    shortfall = generate_simulation(
        count=800,
        seed=43,
        selected_scenarios=["insufficient_cash"],
        as_of_date=as_of_date,
    )

    assert {row["outcome"] for row in funded} == {"settled", "failed", "delayed"}
    assert "settled" in {row["outcome"] for row in shortfall}
    assert any(
        row["events"][-1].payload["cash_cured_by_deadline"]
        for row in shortfall
        if row["outcome"] == "settled"
    )


def test_counterparty_reliability_is_seeded_hidden_and_can_drift() -> None:
    counterparty_id = "synthetic-counterparty"
    earlier = _counterparty_reliability(42, counterparty_id, date(2020, 1, 6))
    later = _counterparty_reliability(42, counterparty_id, date(2026, 12, 1))
    assert earlier != later
    assert _counterparty_reliability(42, counterparty_id, date(2026, 12, 1)) == later
    assert all("reliability" not in column for column in feature_columns(include_graph=True))

    record = generate_simulation(
        count=1,
        seed=42,
        as_of_date=date(2026, 12, 1),
    )[0]
    assert "reliability" not in record["trade"]
    assert all("reliability" not in event.payload for event in record["events"])
