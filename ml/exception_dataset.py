"""Balanced, structured synthetic exception records for the local language model."""

from __future__ import annotations

import json
from typing import Any

from settlesense.simulation import generate_simulation

CATEGORIES = (
    "insufficient_cash",
    "insufficient_securities",
    "instruction_mismatch",
    "counterparty_delay",
)


def make_example(record: dict[str, Any]) -> dict[str, Any]:
    """Create evidence-only input and its schema-constrained synthetic target."""
    trade = record["trade"]
    scenario = str(trade["scenario"])
    if scenario not in CATEGORIES:
        raise ValueError(f"Unsupported exception scenario: {scenario}")
    instruction = record["instructions"]
    evidence = {
        "counterparty": trade["counterparty_name"],
        "region": trade["region"],
        "instrument": trade["instrument_type"],
        "currency": trade["currency"],
        "side": trade["side"],
        "trade_value": str(trade["trade_value"]),
        "quantity": str(trade["quantity"]),
        "cash_available": str(trade["cash_available"]),
        "securities_available": str(trade["securities_available"]),
        "settlement_date": trade["expected_settlement_date"].isoformat(),
        "instructions_matched": bool(instruction["matched"]),
        "counterparty_confirmed": scenario != "counterparty_delay",
    }
    summaries = {
        "insufficient_cash": "Available cash is below the trade value.",
        "insufficient_securities": "Available securities are below the trade quantity.",
        "instruction_mismatch": "Settlement instructions are marked as unmatched.",
        "counterparty_delay": "Counterparty confirmation is pending.",
    }
    target = {
        "category": scenario,
        "summary": summaries[scenario],
        "extracted": {
            "counterparty": evidence["counterparty"],
            "instrument": evidence["instrument"],
            "currency": evidence["currency"],
            "trade_value": evidence["trade_value"],
            "available_cash": evidence["cash_available"],
            "available_securities": evidence["securities_available"],
            "settlement_date": evidence["settlement_date"],
        },
        "investigation_steps": [
            "Verify the reported evidence against the settlement source system.",
            "Contact the responsible operations team before changing settlement data.",
        ],
    }
    return {"evidence": evidence, "target": target}


def build_dataset(*, per_category: int = 300, seed: int = 42) -> list[dict[str, Any]]:
    """Generate an equal number of examples for the four supported exception types."""
    examples: list[dict[str, Any]] = []
    for index, category in enumerate(CATEGORIES):
        records = generate_simulation(
            count=per_category,
            selected_scenarios=[category],
            seed=seed + index,
            simulation_id=f"exception-dataset-{seed}-{category}",
        )
        examples.extend(make_example(record) for record in records)
    return examples


def render_prompt(evidence: dict[str, Any]) -> str:
    """Render the same task prompt for training and inference."""
    task = (
        "Classify this synthetic settlement exception and extract only supported facts. "
        "Return one JSON object with keys category, summary, extracted, investigation_steps. "
        "Allowed categories: insufficient_cash, insufficient_securities, instruction_mismatch, "
        "counterparty_delay. Evidence: " + json.dumps(evidence, sort_keys=True)
    )
    return f"<|im_start|>user\n{task}<|im_end|>\n<|im_start|>assistant\n"
