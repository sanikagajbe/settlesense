"""Load the trained synthetic risk artifacts and score a persisted trade."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from settlesense.intelligence.features import graph_features_for_snapshot
from settlesense.models import (
    RiskPrediction,
    SettlementInstruction,
    SettlementOutcome,
    Trade,
    TradeEvent,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ARTIFACT_DIR = PROJECT_ROOT / "ml" / "artifacts" / "risk"
VALID_STAGES = {"confirmation", "instructions", "pre_settlement"}


def _snapshot_at(trade: Trade, stage: str) -> datetime:
    if stage == "confirmation":
        return trade.executed_at + timedelta(minutes=2)
    if stage == "instructions":
        return trade.executed_at + timedelta(minutes=6)
    return datetime.combine(trade.expected_settlement_date, time(9), tzinfo=timezone.utc)


def _artifact(stage: str) -> dict[str, Any]:
    if stage not in VALID_STAGES:
        raise ValueError(f"Unknown prediction stage: {stage}")
    path = ARTIFACT_DIR / f"{stage}.joblib"
    if not path.exists():
        raise FileNotFoundError(f"Risk model artifact is not available: {path}")
    import joblib

    return joblib.load(path)


def _historical_rows(session: Session, trade: Trade, snapshot: datetime) -> list[dict[str, Any]]:
    pairs = session.execute(
        select(Trade, SettlementOutcome)
        .join(SettlementOutcome, SettlementOutcome.trade_id == Trade.id)
        .options(joinedload(Trade.counterparty))
        .where(
            Trade.id != trade.id,
            Trade.expected_settlement_date < trade.expected_settlement_date,
            SettlementOutcome.recorded_at <= snapshot,
        )
    ).all()
    histories: list[dict[str, Any]] = []
    for prior, outcome in pairs:
        instructions = session.scalars(
            select(SettlementInstruction)
            .where(SettlementInstruction.trade_id == prior.id)
            .order_by(SettlementInstruction.version.desc())
        ).first()
        histories.append(
            {
                "trade": prior,
                "target": int(outcome.outcome in {"failed", "delayed"}),
                "instruction": instructions,
            }
        )
    return histories


def _feature_row(session: Session, trade: Trade, stage: str, columns: list[str]) -> dict[str, Any]:
    import math
    from collections import Counter

    import networkx as nx

    snapshot = _snapshot_at(trade, stage)
    if snapshot > datetime.now(timezone.utc):
        raise ValueError("The selected prediction snapshot has not occurred yet")
    history = _historical_rows(session, trade, snapshot)
    cp_history = [row for row in history if row["trade"].counterparty_id == trade.counterparty_id]
    prior_failures = sum(row["target"] for row in cp_history)
    global_failures = sum(row["target"] for row in history)
    instruction_event = (
        session.execute(
            select(TradeEvent)
            .where(
                TradeEvent.trade_id == trade.id,
                TradeEvent.event_type == "settlement.instructions",
                TradeEvent.occurred_at <= snapshot,
            )
            .order_by(TradeEvent.occurred_at.desc(), TradeEvent.sequence_number.desc())
        )
        .scalars()
        .first()
    )
    instruction = instruction_event.payload if instruction_event else None

    graph = nx.Graph()
    node_counts: Counter[tuple[str, str]] = Counter()
    node_failures: Counter[tuple[str, str]] = Counter()
    for row in history:
        prior = row["trade"]
        entities = [
            ("counterparty", str(prior.counterparty_id)),
            ("instrument", str(prior.instrument_type)),
            ("currency", str(prior.currency)),
        ]
        old_instruction = row["instruction"]
        if old_instruction:
            entities.extend(
                ("account", str(account))
                for account in (old_instruction.cash_account, old_instruction.securities_account)
            )
        trade_node = ("trade", str(prior.id))
        graph.add_node(trade_node, node_type="trade", target=row["target"])
        for entity in entities:
            if entity not in graph:
                graph.add_node(entity, node_type=entity[0])
            graph.add_edge(trade_node, entity)
            node_counts[entity] += 1
            node_failures[entity] += row["target"]
    for node in graph.nodes:
        if node[0] != "trade":
            graph.nodes[node]["resolved_trades"] = node_counts[node]
            graph.nodes[node]["resolved_failures"] = node_failures[node]

    trade_value = float(trade.trade_value)
    quantity = float(trade.quantity)
    row = {
        "instrument_type": trade.instrument_type,
        "currency": trade.currency,
        "side": trade.side,
        "counterparty_region": trade.counterparty.region,
        "instructions_known": int(instruction is not None),
        "instructions_matched": int(bool(instruction.get("matched", False))) if instruction else 0,
        "log_trade_value": math.log1p(trade_value),
        "cash_coverage_ratio": float(trade.cash_available) / trade_value,
        "securities_coverage_ratio": float(trade.securities_available) / quantity,
        "hours_to_settlement": max(
            0.0,
            (
                datetime.combine(trade.expected_settlement_date, time(15), tzinfo=timezone.utc)
                - snapshot
            ).total_seconds()
            / 3600.0,
        ),
        "counterparty_prior_trades": len(cp_history),
        "counterparty_prior_failure_rate": (
            prior_failures / len(cp_history) if cp_history else 0.0
        ),
        "global_prior_failure_rate": (global_failures / len(history) if history else 0.0),
    }
    row.update(
        graph_features_for_snapshot(
            graph,
            str(trade.counterparty_id),
            trade.instrument_type,
            trade.currency,
            instruction,
        )
    )
    return {key: row[key] for key in columns}


def predict_trade_risk(session: Session, trade_id: str, stage: str) -> dict[str, Any]:
    """Score and persist one point-in-time prediction with local feature attributions."""
    import numpy as np
    import pandas as pd
    import shap

    trade = session.scalar(
        select(Trade).options(joinedload(Trade.counterparty)).where(Trade.id == trade_id)
    )
    if trade is None:
        raise LookupError("Trade not found")
    artifact = _artifact(stage)
    feature_data = _feature_row(session, trade, stage, artifact["feature_columns"])
    frame = pd.DataFrame([feature_data], columns=artifact["feature_columns"])
    pipeline = artifact["pipeline"]
    probability = float(pipeline.predict_proba(frame)[0, 1])
    threshold = float(artifact["threshold"])
    category = (
        "high"
        if probability >= threshold
        else "moderate"
        if probability >= threshold / 2
        else "low"
    )

    transformer = pipeline.named_steps["preprocess"]
    classifier = pipeline.named_steps["classifier"]
    transformed = transformer.transform(frame)
    if hasattr(transformed, "toarray"):
        transformed = transformed.toarray()
    background_frame = artifact["explanation_background"]
    background = transformer.transform(background_frame)
    if hasattr(background, "toarray"):
        background = background.toarray()
    names = transformer.get_feature_names_out().tolist()
    explainer = shap.Explainer(
        lambda values: classifier.predict_proba(values)[:, 1],
        background,
        algorithm="permutation",
    )
    explanation = explainer(
        transformed,
        max_evals=2 * len(names) + 1,
        batch_size=16,
    ).values
    attribution = np.asarray(explanation).reshape(-1)
    strongest = np.argsort(np.abs(attribution))[::-1][:8]
    shap_factors = [
        {"feature": names[int(index)], "contribution": float(attribution[index])}
        for index in strongest
    ]
    now = datetime.now(timezone.utc)
    prediction = RiskPrediction(
        id=str(uuid.uuid4()),
        trade_id=trade_id,
        prediction_stage=stage,
        probability=probability,
        risk_category=category,
        model_version=f"{artifact['model_name']}-seed42-synthetic-v1",
        explanation={
            "synthetic_only": True,
            "threshold": threshold,
            "shap_factors": shap_factors,
            "input_features": feature_data,
        },
        predicted_at=now,
    )
    session.add(prediction)
    session.commit()
    return {
        "id": prediction.id,
        "trade_id": trade_id,
        "prediction_stage": stage,
        "probability": probability,
        "risk_category": category,
        "model_version": prediction.model_version,
        "explanation": prediction.explanation,
        "predicted_at": prediction.predicted_at,
        "synthetic_only": True,
    }
