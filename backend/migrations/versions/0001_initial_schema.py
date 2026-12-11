"""Create the initial SettleSense persistence schema."""

import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "counterparties",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("region", sa.String(40), nullable=False),
    )
    op.create_table(
        "simulations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("requested_count", sa.Integer(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
    )
    op.create_index("ix_simulations_status", "simulations", ["status"])
    op.create_table(
        "trades",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("simulation_id", sa.String(36), sa.ForeignKey("simulations.id"), nullable=False),
        sa.Column(
            "counterparty_id", sa.String(36), sa.ForeignKey("counterparties.id"), nullable=False
        ),
        sa.Column("instrument_type", sa.String(40), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False),
        sa.Column("trade_value", sa.Numeric(18, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expected_settlement_date", sa.Date(), nullable=False),
        sa.Column("cash_available", sa.Numeric(18, 2), nullable=False),
        sa.Column("securities_available", sa.Numeric(18, 4), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("last_event_sequence", sa.Integer(), nullable=False),
        sa.Column("scenario", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_trades_simulation_id", "trades", ["simulation_id"])
    op.create_index("ix_trades_counterparty_id", "trades", ["counterparty_id"])
    op.create_index("ix_trades_status", "trades", ["status"])
    op.create_index(
        "ix_trades_status_settlement_date", "trades", ["status", "expected_settlement_date"]
    )
    op.create_index(
        "ix_trades_counterparty_date", "trades", ["counterparty_id", "expected_settlement_date"]
    )

    op.create_table(
        "settlement_instructions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("trade_id", sa.String(36), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("securities_account", sa.String(80), nullable=False),
        sa.Column("cash_account", sa.String(80), nullable=False),
        sa.Column("place_of_settlement", sa.String(80), nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_settlement_instructions_trade_id", "settlement_instructions", ["trade_id"])
    op.create_index(
        "ix_instructions_trade_version", "settlement_instructions", ["trade_id", "version"]
    )

    op.create_table(
        "trade_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("trade_id", sa.String(36), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("correlation_id", sa.String(36), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("replay_of", sa.String(36), nullable=True),
    )
    op.create_index("ix_trade_events_trade_id", "trade_events", ["trade_id"])
    op.create_index("ix_trade_events_event_type", "trade_events", ["event_type"])
    op.create_index(
        "ix_trade_events_trade_sequence", "trade_events", ["trade_id", "sequence_number"]
    )

    op.create_table(
        "settlement_outcomes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("trade_id", sa.String(36), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(60), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_settlement_outcomes_trade_id", "settlement_outcomes", ["trade_id"])
    op.create_table(
        "risk_predictions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trade_id", sa.String(36), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("prediction_stage", sa.String(40), nullable=False),
        sa.Column("probability", sa.Numeric(6, 5), nullable=False),
        sa.Column("risk_category", sa.String(24), nullable=False),
        sa.Column("model_version", sa.String(80), nullable=False),
        sa.Column("explanation", sa.JSON(), nullable=False),
        sa.Column("predicted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_risk_predictions_trade_id", "risk_predictions", ["trade_id"])

    op.create_table(
        "exceptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trade_id", sa.String(36), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column(
            "source_event_id", sa.String(36), sa.ForeignKey("trade_events.event_id"), nullable=False
        ),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_event_id"),
    )
    op.create_index("ix_exceptions_trade_id", "exceptions", ["trade_id"])
    op.create_index("ix_exceptions_status", "exceptions", ["status"])
    op.create_index("ix_exceptions_status_created", "exceptions", ["status", "created_at"])

    op.create_table(
        "investigation_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exception_id", sa.String(36), sa.ForeignKey("exceptions.id"), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_investigation_records_exception_id", "investigation_records", ["exception_id"]
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("topic", sa.String(100), nullable=False),
        sa.Column("message", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_outbox_events_event_id", "outbox_events", ["event_id"])
    op.create_index("ix_outbox_events_status", "outbox_events", ["status"])
    op.create_index("ix_outbox_status_retry", "outbox_events", ["status", "next_attempt_at"])
    op.create_table(
        "worker_health",
        sa.Column("worker_name", sa.String(80), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("last_heartbeat", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_events", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("worker_health")
    op.drop_table("outbox_events")
    op.drop_table("investigation_records")
    op.drop_table("exceptions")
    op.drop_table("risk_predictions")
    op.drop_table("settlement_outcomes")
    op.drop_table("trade_events")
    op.drop_table("settlement_instructions")
    op.drop_table("trades")
    op.drop_table("simulations")
    op.drop_table("counterparties")
