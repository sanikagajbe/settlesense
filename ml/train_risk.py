"""Train and temporally evaluate synthetic settlement-failure risk models."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

from settlesense.intelligence.features import (
    CATEGORICAL_FEATURES,
    GRAPH_FEATURES,
    NUMERIC_FEATURES,
    STAGES,
    build_feature_frame,
    feature_columns,
    validate_feature_frame,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARTIFACT_DIR = PROJECT_ROOT / "ml" / "artifacts" / "risk"


def temporal_split(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Split by cohort date and require training labels to resolve before each cutoff."""
    cohort_dates = sorted(pd.to_datetime(frame["cohort_date"]).dt.date.unique())
    if len(cohort_dates) < 10:
        raise ValueError("At least 10 weekly cohorts are required for temporal evaluation")
    train_cut_index = max(1, int(len(cohort_dates) * 0.60))
    validation_cut_index = max(train_cut_index + 1, int(len(cohort_dates) * 0.80))
    validation_cut_index = min(validation_cut_index, len(cohort_dates) - 1)
    train_cut = cohort_dates[train_cut_index]
    validation_cut = cohort_dates[validation_cut_index]
    train_cut_at = datetime.combine(train_cut, time.min, tzinfo=timezone.utc)
    validation_cut_at = datetime.combine(validation_cut, time.min, tzinfo=timezone.utc)

    cohort = pd.to_datetime(frame["cohort_date"]).dt.date
    label_time = pd.to_datetime(frame["label_available_at"], utc=True)
    train = frame.loc[(cohort < train_cut) & (label_time < train_cut_at)].copy()
    validation = frame.loc[
        (cohort >= train_cut) & (cohort < validation_cut) & (label_time < validation_cut_at)
    ].copy()
    test = frame.loc[(cohort >= validation_cut)].copy()
    if min(len(train), len(validation), len(test)) == 0:
        raise ValueError("Temporal split produced an empty partition")
    if train["target"].nunique() != 2 or validation["target"].nunique() != 2:
        raise ValueError("Train and validation partitions must contain both target classes")
    return train, validation, test


def make_pipeline(model: Any, columns: list[str]) -> Pipeline:
    """Build an explicit preprocessing and estimator pipeline."""
    categorical = [name for name in CATEGORICAL_FEATURES if name in columns]
    numeric = [name for name in [*NUMERIC_FEATURES, *GRAPH_FEATURES] if name in columns]
    preprocess = ColumnTransformer(
        transformers=[
            (
                "categorical",
                Pipeline(
                    steps=[
                        ("impute", SimpleImputer(strategy="most_frequent")),
                        ("encode", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                categorical,
            ),
            (
                "numeric",
                Pipeline(
                    steps=[
                        ("impute", SimpleImputer(strategy="median")),
                        ("scale", StandardScaler()),
                    ]
                ),
                numeric,
            ),
        ],
        remainder="drop",
    )
    return Pipeline([("preprocess", preprocess), ("classifier", model)])


def candidate_models(y_train: pd.Series, seed: int) -> dict[str, Any]:
    """Return fixed, reproducible model configurations for a fair baseline study."""
    positives = int(y_train.sum())
    negatives = len(y_train) - positives
    return {
        "logistic_regression": LogisticRegression(
            max_iter=1000,
            class_weight="balanced",
            random_state=seed,
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=160,
            min_samples_leaf=3,
            class_weight="balanced_subsample",
            n_jobs=4,
            random_state=seed,
        ),
        "xgboost": XGBClassifier(
            n_estimators=160,
            max_depth=4,
            learning_rate=0.05,
            subsample=0.9,
            colsample_bytree=0.9,
            scale_pos_weight=negatives / max(positives, 1),
            eval_metric="logloss",
            tree_method="hist",
            n_jobs=4,
            random_state=seed,
        ),
    }


def choose_threshold(y_true: np.ndarray, probabilities: np.ndarray) -> float:
    """Choose an F1 threshold on validation data only."""
    precision, recall, thresholds = precision_recall_curve(y_true, probabilities)
    if len(thresholds) == 0:
        return 0.5
    denominator = precision[:-1] + recall[:-1]
    f1_values = np.divide(
        2 * precision[:-1] * recall[:-1],
        denominator,
        out=np.zeros_like(denominator),
        where=denominator > 0,
    )
    return float(thresholds[int(np.argmax(f1_values))])


def calibration_error(y_true: np.ndarray, probabilities: np.ndarray, bins: int = 10) -> float:
    """Compute expected calibration error with equal-width probability bins."""
    edges = np.linspace(0.0, 1.0, bins + 1)
    error = 0.0
    for index in range(bins):
        in_bin = (probabilities >= edges[index]) & (
            probabilities < edges[index + 1]
            if index < bins - 1
            else probabilities <= edges[index + 1]
        )
        if in_bin.any():
            error += float(in_bin.mean()) * abs(
                float(probabilities[in_bin].mean()) - float(y_true[in_bin].mean())
            )
    return error


def evaluate(
    y_true: np.ndarray,
    probabilities: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    """Calculate class-sensitive, ranking, and calibration metrics."""
    predictions = probabilities >= threshold
    tn, fp, fn, tp = confusion_matrix(y_true, predictions, labels=[0, 1]).ravel()
    return {
        "precision": float(precision_score(y_true, predictions, zero_division=0)),
        "recall": float(recall_score(y_true, predictions, zero_division=0)),
        "f1": float(f1_score(y_true, predictions, zero_division=0)),
        "pr_auc": float(average_precision_score(y_true, probabilities)),
        "roc_auc": float(roc_auc_score(y_true, probabilities)),
        "brier_score": float(brier_score_loss(y_true, probabilities)),
        "expected_calibration_error": calibration_error(y_true, probabilities),
        "false_positive_rate": float(fp / (fp + tn)) if fp + tn else 0.0,
        "threshold": float(threshold),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "positive_rate": float(np.mean(y_true)),
    }


def explain_features(
    pipeline: Pipeline,
    rows: pd.DataFrame,
    columns: list[str],
    background_rows: pd.DataFrame | None = None,
    sample_size: int = 96,
) -> list[dict[str, Any]]:
    """Compute global SHAP attribution for a small held-out sample."""
    transform = pipeline.named_steps["preprocess"]
    model = pipeline.named_steps["classifier"]
    sample = rows[columns].sample(min(32, sample_size, len(rows)), random_state=19)
    transformed = transform.transform(sample)
    names = transform.get_feature_names_out().tolist()
    try:
        explainer = shap.TreeExplainer(model)
        values = explainer.shap_values(transformed)
        if isinstance(values, list):
            values = values[-1]
        values = np.asarray(values)
    except (TypeError, ValueError, KeyError):
        # Fall back to permutation SHAP when a tree library changes its model format.
        reference_rows = background_rows if background_rows is not None else rows
        reference = reference_rows[columns].sample(min(32, len(reference_rows)), random_state=23)
        background = transform.transform(reference)
        if hasattr(background, "toarray"):
            background = background.toarray()
        explain_values = transformed.toarray() if hasattr(transformed, "toarray") else transformed

        def predictor(matrix: np.ndarray) -> np.ndarray:
            return model.predict_proba(matrix)[:, 1]

        explainer = shap.Explainer(predictor, background, algorithm="permutation")
        values = explainer(
            explain_values,
            max_evals=2 * len(names) + 1,
            batch_size=16,
        ).values
        values = np.asarray(values)
    if values.ndim == 3:
        values = values[:, :, -1]
    importance = np.abs(values).mean(axis=0)
    top = np.argsort(importance)[::-1][:15]
    return [
        {"feature": names[int(index)], "mean_abs_shap": float(importance[index])} for index in top
    ]


def run_experiment(
    *,
    trade_count: int = 15_600,
    seed: int = 42,
    artifact_dir: Path = DEFAULT_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Train core and graph models per stage, select on validation, report held-out test."""
    frame = build_feature_frame(trade_count=trade_count, seed=seed)
    validate_feature_frame(frame)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "synthetic_only": True,
        "label_definition": "1 when final synthetic outcome is failed or delayed; otherwise 0",
        "seed": seed,
        "trades": trade_count,
        "prediction_rows": int(len(frame)),
        "stages": {},
    }

    for stage in STAGES:
        stage_rows = frame.loc[frame["stage"] == stage].copy()
        train, validation, test = temporal_split(stage_rows)
        stage_result: dict[str, Any] = {
            "rows": {"train": len(train), "validation": len(validation), "test": len(test)},
            "class_rates": {
                name: float(part["target"].mean())
                for name, part in (("train", train), ("validation", validation), ("test", test))
            },
            "validation_candidates": {},
            "test_results": {},
        }
        fitted: dict[tuple[str, bool], tuple[Pipeline, float, float]] = {}

        for include_graph in (False, True):
            columns = feature_columns(include_graph=include_graph)
            for model_name, model in candidate_models(train["target"], seed).items():
                pipeline = make_pipeline(model, columns)
                pipeline.fit(train[columns], train["target"])
                validation_probabilities = pipeline.predict_proba(validation[columns])[:, 1]
                threshold = choose_threshold(
                    validation["target"].to_numpy(), validation_probabilities
                )
                validation_metrics = evaluate(
                    validation["target"].to_numpy(), validation_probabilities, threshold
                )
                key = (model_name, include_graph)
                fitted[key] = (pipeline, threshold, validation_metrics["pr_auc"])
                candidate_name = f"{model_name}_{'graph' if include_graph else 'core'}"
                stage_result["validation_candidates"][candidate_name] = validation_metrics

        winner = max(fitted, key=lambda key: fitted[key][2])
        selected_model, include_graph = winner
        pipeline, threshold, _ = fitted[winner]
        columns = feature_columns(include_graph=include_graph)
        test_probabilities = pipeline.predict_proba(test[columns])[:, 1]
        stage_result["selected"] = {
            "model": selected_model,
            "graph_features": include_graph,
            "threshold_from_validation": threshold,
        }
        stage_result["test_results"] = evaluate(
            test["target"].to_numpy(), test_probabilities, threshold
        )
        stage_result["test_results"]["shap_top_features"] = explain_features(
            pipeline, test, columns, background_rows=train
        )
        stage_result["graph_gain_validation_pr_auc"] = {
            model_name: fitted[(model_name, True)][2] - fitted[(model_name, False)][2]
            for model_name in ("logistic_regression", "random_forest", "xgboost")
        }
        joblib.dump(
            {
                "pipeline": pipeline,
                "stage": stage,
                "feature_columns": columns,
                "explanation_background": train[columns].sample(
                    min(32, len(train)), random_state=seed
                ),
                "threshold": threshold,
                "model_name": selected_model,
                "graph_features": include_graph,
                "synthetic_only": True,
            },
            artifact_dir / f"{stage}.joblib",
        )
        report["stages"][stage] = stage_result

    report_path = artifact_dir / "evaluation.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trades", type=int, default=15_600)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--artifact-dir", type=Path, default=DEFAULT_ARTIFACT_DIR)
    args = parser.parse_args()
    report = run_experiment(
        trade_count=args.trades,
        seed=args.seed,
        artifact_dir=args.artifact_dir,
    )
    for stage, result in report["stages"].items():
        metrics = result["test_results"]
        print(
            f"{stage}: selected={result['selected']['model']} "
            f"graph={result['selected']['graph_features']} "
            f"PR-AUC={metrics['pr_auc']:.3f} recall={metrics['recall']:.3f} "
            f"precision={metrics['precision']:.3f} F1={metrics['f1']:.3f} "
            f"FPR={metrics['false_positive_rate']:.3f} Brier={metrics['brier_score']:.3f}"
        )
    print(f"Detailed report: {args.artifact_dir / 'evaluation.json'}")


if __name__ == "__main__":
    main()
