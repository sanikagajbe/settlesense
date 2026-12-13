"""Point-in-time features and a historical relationship graph for synthetic trades."""

from __future__ import annotations

import math
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

import networkx as nx
import pandas as pd

from settlesense.simulation import generate_simulation

STAGES = ("confirmation", "instructions", "pre_settlement")
POSITIVE_OUTCOMES = {"failed", "delayed"}
CATEGORICAL_FEATURES = (
    "instrument_type",
    "currency",
    "side",
    "counterparty_region",
    "instructions_known",
    "instructions_matched",
)
NUMERIC_FEATURES = (
    "log_trade_value",
    "cash_coverage_ratio",
    "securities_coverage_ratio",
    "hours_to_settlement",
    "counterparty_prior_trades",
    "counterparty_prior_failure_rate",
    "global_prior_failure_rate",
)
GRAPH_FEATURES = (
    "graph_counterparty_degree",
    "graph_instrument_degree",
    "graph_currency_degree",
    "graph_related_trade_count",
    "graph_related_failure_rate",
    "graph_account_degree",
)


def feature_columns(include_graph: bool = False) -> list[str]:
    """Return the model columns for a core or graph-augmented experiment."""
    columns = [*CATEGORICAL_FEATURES, *NUMERIC_FEATURES]
    if include_graph:
        columns.extend(GRAPH_FEATURES)
    return columns


def _snapshot_times(record: dict[str, Any]) -> dict[str, datetime]:
    trade = record["trade"]
    execution = trade["executed_at"]
    settlement_date = trade["expected_settlement_date"]
    return {
        "confirmation": execution + timedelta(minutes=2),
        "instructions": execution + timedelta(minutes=6),
        "pre_settlement": datetime.combine(settlement_date, time(9, 0), tzinfo=timezone.utc),
    }


def _latest_instruction(record: dict[str, Any], snapshot_at: datetime) -> dict[str, Any] | None:
    available = [
        event.payload
        for event in record["events"]
        if event.event_type == "settlement.instructions" and event.occurred_at <= snapshot_at
    ]
    return max(available, key=lambda payload: int(payload.get("version", 1))) if available else None


def graph_features_for_snapshot(
    graph: nx.Graph,
    counterparty_id: str,
    instrument: str,
    currency: str,
    instruction: dict[str, Any] | None,
) -> dict[str, float]:
    entities = [
        ("counterparty", counterparty_id),
        ("instrument", instrument),
        ("currency", currency),
    ]
    account_node = None
    if instruction is not None:
        for account in (instruction.get("cash_account"), instruction.get("securities_account")):
            if account:
                entities.append(("account", str(account)))
                account_node = account_node or ("account", str(account))

    def degree(node: tuple[str, str]) -> float:
        return float(graph.degree(node)) if node in graph else 0.0

    counts = [
        graph.nodes[node] if node in graph else {"resolved_trades": 0, "resolved_failures": 0}
        for node in entities
    ]
    related_count = sum(int(item["resolved_trades"]) for item in counts)
    related_failures = sum(int(item["resolved_failures"]) for item in counts)
    return {
        "graph_counterparty_degree": degree(("counterparty", counterparty_id)),
        "graph_instrument_degree": degree(("instrument", instrument)),
        "graph_currency_degree": degree(("currency", currency)),
        "graph_related_trade_count": float(related_count),
        "graph_related_failure_rate": (related_failures / related_count if related_count else 0.0),
        "graph_account_degree": degree(account_node) if account_node else 0.0,
    }


def add_resolved_trade_to_graph(graph: nx.Graph, record: dict[str, Any]) -> None:
    trade = record["trade"]
    instruction = record["final_instruction"]
    label = int(record["target"])
    trade_node = ("trade", str(trade["id"]))
    entities = [
        ("counterparty", str(trade["counterparty_id"])),
        ("instrument", str(trade["instrument_type"])),
        ("currency", str(trade["currency"])),
    ]
    if instruction:
        for account in (instruction.get("cash_account"), instruction.get("securities_account")):
            if account:
                entities.append(("account", str(account)))

    graph.add_node(trade_node, node_type="trade", target=label)
    for entity in entities:
        if entity not in graph:
            graph.add_node(
                entity,
                node_type=entity[0],
                resolved_trades=0,
                resolved_failures=0,
            )
        graph.nodes[entity]["resolved_trades"] += 1
        graph.nodes[entity]["resolved_failures"] += label
        graph.add_edge(trade_node, entity, relation=entity[0])


def build_feature_frame(
    *,
    trade_count: int = 15_600,
    seed: int = 42,
    start_date: date = date(2020, 1, 6),
    cohort_size: int = 100,
) -> pd.DataFrame:
    """Generate weekly synthetic cohorts with three point-in-time prediction rows."""
    if trade_count < 300:
        raise ValueError("trade_count must be at least 300 for temporal model evaluation")
    if cohort_size < 1:
        raise ValueError("cohort_size must be positive")

    batches = (trade_count + cohort_size - 1) // cohort_size
    history_count: Counter[str] = Counter()
    history_failures: Counter[str] = Counter()
    global_count = 0
    global_failures = 0
    graph = nx.Graph()
    output: list[dict[str, Any]] = []
    remaining = trade_count

    for batch_index in range(batches):
        batch_count = min(cohort_size, remaining)
        cohort_date = start_date + timedelta(weeks=batch_index)
        records = generate_simulation(
            count=batch_count,
            seed=seed + batch_index,
            reliability_seed=seed,
            as_of_date=cohort_date,
            simulation_id=f"ml-cohort-{seed}-{batch_index}",
        )
        prepared: list[dict[str, Any]] = []

        for record in records:
            trade = record["trade"]
            label = int(record["outcome"] in POSITIVE_OUTCOMES)
            prepared_record = {
                **record,
                "target": label,
                "cohort_date": cohort_date,
                "resolution_at": datetime.combine(
                    trade["expected_settlement_date"], time(18, 0), tzinfo=timezone.utc
                ),
                "final_instruction": max(
                    (
                        event.payload
                        for event in record["events"]
                        if event.event_type == "settlement.instructions"
                    ),
                    key=lambda payload: int(payload.get("version", 1)),
                ),
            }
            prepared.append(prepared_record)

            for stage, snapshot_at in _snapshot_times(record).items():
                instruction = _latest_instruction(record, snapshot_at)
                instruction_known = instruction is not None
                value = float(trade["trade_value"])
                quantity = float(trade["quantity"])
                prior_count = history_count[str(trade["counterparty_id"])]
                prior_failures = history_failures[str(trade["counterparty_id"])]
                row: dict[str, Any] = {
                    "trade_id": str(trade["id"]),
                    "cohort_date": cohort_date,
                    "prediction_at": snapshot_at,
                    "label_available_at": prepared_record["resolution_at"],
                    "stage": stage,
                    "target": label,
                    "instrument_type": str(trade["instrument_type"]),
                    "currency": str(trade["currency"]),
                    "side": str(trade["side"]),
                    "counterparty_region": str(trade["region"]),
                    "instructions_known": int(instruction_known),
                    "instructions_matched": int(instruction["matched"]) if instruction else 0,
                    "log_trade_value": math.log1p(value),
                    "cash_coverage_ratio": float(trade["cash_available"]) / value,
                    "securities_coverage_ratio": float(trade["securities_available"]) / quantity,
                    "hours_to_settlement": max(
                        0.0,
                        (
                            datetime.combine(
                                trade["expected_settlement_date"],
                                time(15, 0),
                                tzinfo=timezone.utc,
                            )
                            - snapshot_at
                        ).total_seconds()
                        / 3600.0,
                    ),
                    "counterparty_prior_trades": prior_count,
                    "counterparty_prior_failure_rate": (
                        prior_failures / prior_count if prior_count else 0.0
                    ),
                    "global_prior_failure_rate": (
                        global_failures / global_count if global_count else 0.0
                    ),
                }
                row.update(
                    graph_features_for_snapshot(
                        graph,
                        str(trade["counterparty_id"]),
                        str(trade["instrument_type"]),
                        str(trade["currency"]),
                        instruction,
                    )
                )
                output.append(row)

        # Outcomes from this cohort become historical information only in later cohorts.
        for record in prepared:
            trade = record["trade"]
            counterparty_id = str(trade["counterparty_id"])
            label = int(record["target"])
            history_count[counterparty_id] += 1
            history_failures[counterparty_id] += label
            global_count += 1
            global_failures += label
            add_resolved_trade_to_graph(graph, record)
        remaining -= batch_count

    return pd.DataFrame(output)


def validate_feature_frame(frame: pd.DataFrame) -> None:
    """Fail fast if the target or post-outcome fields leaked into model features."""
    forbidden = {"scenario", "outcome", "reason", "status", "target", "label_available_at"}
    leaked = forbidden.intersection(feature_columns(include_graph=True))
    if leaked:
        raise ValueError(f"Target or post-outcome columns present: {sorted(leaked)}")
    if frame.empty:
        raise ValueError("Feature frame is empty")
    if set(frame["stage"].unique()) != set(STAGES):
        raise ValueError(
            "Feature frame must contain confirmation, instructions, and pre_settlement"
        )
    if not (frame["prediction_at"] < frame["label_available_at"]).all():
        raise ValueError("Every snapshot must occur before its label becomes available")


def rows_for_stage(frame: pd.DataFrame, stage: str) -> pd.DataFrame:
    """Return one stage's rows after checking point-in-time feature invariants."""
    if stage not in STAGES:
        raise ValueError(f"Unknown prediction stage: {stage}")
    selected = frame.loc[frame["stage"] == stage].copy()
    validate_feature_frame(selected.assign(stage=stage))
    return selected
