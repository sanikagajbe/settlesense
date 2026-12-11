from datetime import date

from ml.train_risk import temporal_split

from settlesense.intelligence.features import (
    GRAPH_FEATURES,
    STAGES,
    build_feature_frame,
    feature_columns,
    validate_feature_frame,
)


def test_generated_rows_are_point_in_time_and_exclude_outcome_fields() -> None:
    frame = build_feature_frame(trade_count=300, seed=7)

    validate_feature_frame(frame)
    assert set(frame["stage"]) == set(STAGES)
    assert (frame["prediction_at"] < frame["label_available_at"]).all()
    assert not {"scenario", "outcome", "reason", "target"}.intersection(
        feature_columns(include_graph=True)
    )

    confirmation = frame.loc[frame["stage"] == "confirmation"]
    instructions = frame.loc[frame["stage"] == "instructions"]
    assert confirmation["instructions_known"].eq(0).all()
    assert instructions["instructions_known"].eq(1).all()


def test_history_and_graph_features_only_use_prior_weekly_cohorts() -> None:
    frame = build_feature_frame(trade_count=300, seed=11)
    first_cohort = min(frame["cohort_date"])
    first_rows = frame.loc[frame["cohort_date"] == first_cohort]
    assert first_rows["counterparty_prior_trades"].eq(0).all()
    assert first_rows["global_prior_failure_rate"].eq(0).all()
    assert first_rows[list(GRAPH_FEATURES)].eq(0).all().all()

    later_rows = frame.loc[frame["cohort_date"] > first_cohort]
    assert later_rows["counterparty_prior_trades"].gt(0).any()
    assert later_rows["graph_counterparty_degree"].gt(0).any()


def test_generated_dates_are_reproducible() -> None:
    first = build_feature_frame(trade_count=300, seed=19, start_date=date(2021, 1, 4))
    second = build_feature_frame(trade_count=300, seed=19, start_date=date(2021, 1, 4))
    columns = ["trade_id", "stage", "target", "log_trade_value", "cohort_date"]
    assert first[columns].equals(second[columns])


def test_temporal_split_keeps_label_resolution_before_later_cohorts() -> None:
    frame = build_feature_frame(trade_count=1_000, seed=23)
    stage_rows = frame.loc[frame["stage"] == "confirmation"]

    train, validation, test = temporal_split(stage_rows)

    assert max(train["cohort_date"]) < min(validation["cohort_date"])
    assert max(validation["cohort_date"]) < min(test["cohort_date"])
    assert max(train["label_available_at"]).date() < min(validation["cohort_date"])
    assert max(validation["label_available_at"]).date() < min(test["cohort_date"])
