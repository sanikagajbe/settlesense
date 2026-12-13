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


def rules_baseline_scores(rows: pd.DataFrame) -> np.ndarray:
    """Return a deterministic, stage-aware flag for observable shortfalls/mismatches."""
    cash_short = rows["cash_coverage_ratio"].to_numpy() < 1.0
    securities_short = rows["securities_coverage_ratio"].to_numpy() < 1.0
    instruction_known = rows["instructions_known"].to_numpy().astype(bool)
    instruction_mismatch = instruction_known & (rows["instructions_matched"].to_numpy() == 0)
    return (cash_short | securities_short | instruction_mismatch).astype(float)


SUMMARY_METRICS = (
    "precision",
    "recall",
    "f1",
    "pr_auc",
    "roc_auc",
    "brier_score",
    "expected_calibration_error",
    "false_positive_rate",
    "positive_rate",
)


def summarize_seed_metrics(results: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Summarize seed-level test metrics with mean, sample SD, and observed range."""
    summary = {}
    for metric in SUMMARY_METRICS:
        values = np.asarray([result[metric] for result in results], dtype=float)
        summary[metric] = {
            "mean": float(values.mean()),
            "sample_std": float(values.std(ddof=1)) if len(values) > 1 else 0.0,
            "min": float(values.min()),
            "max": float(values.max()),
        }
    return summary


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
    artifact_dir: Path | None = DEFAULT_ARTIFACT_DIR,
    graph_allowed_by_stage: dict[str, bool] | None = None,
    include_shap: bool = True,
) -> dict[str, Any]:
    """Compare one seed's rules/core/graph candidates using temporal validation and test sets."""
    frame = build_feature_frame(trade_count=trade_count, seed=seed)
    validate_feature_frame(frame)
    if artifact_dir is not None:
        artifact_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "synthetic_only": True,
        "label_definition": "1 when final synthetic outcome is failed or delayed; otherwise 0",
        "seed": seed,
        "trades": trade_count,
        "prediction_rows": int(len(frame)),
        "rules_baseline_definition": (
            "Flag if a known cash/securities coverage ratio is below 1, or known instructions "
            "are unmatched. This binary flag is a heuristic, not a calibrated probability."
        ),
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
            "test_candidates": {},
            "test_results": {},
            "rules_baseline": {},
        }
        fitted: dict[tuple[str, bool], dict[str, Any]] = {}

        for include_graph in (False, True):
            if include_graph and graph_allowed_by_stage is not None:
                if not graph_allowed_by_stage.get(stage, False):
                    continue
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
                test_probabilities = pipeline.predict_proba(test[columns])[:, 1]
                test_metrics = evaluate(test["target"].to_numpy(), test_probabilities, threshold)
                fitted[key] = {
                    "pipeline": pipeline,
                    "threshold": threshold,
                    "validation_pr_auc": validation_metrics["pr_auc"],
                    "validation_metrics": validation_metrics,
                    "test_probabilities": test_probabilities,
                    "test_metrics": test_metrics,
                    "columns": columns,
                }
                candidate_name = f"{model_name}_{'graph' if include_graph else 'core'}"
                stage_result["validation_candidates"][candidate_name] = validation_metrics
                stage_result["test_candidates"][candidate_name] = test_metrics

        winner = max(fitted, key=lambda key: fitted[key]["validation_pr_auc"])
        selected_model, include_graph = winner
        selected = fitted[winner]
        pipeline = selected["pipeline"]
        threshold = selected["threshold"]
        columns = selected["columns"]
        stage_result["selected"] = {
            "model": selected_model,
            "graph_features": include_graph,
            "threshold_from_validation": threshold,
        }
        stage_result["test_results"] = dict(selected["test_metrics"])
        if include_shap:
            stage_result["test_results"]["shap_top_features"] = explain_features(
                pipeline, test, columns, background_rows=train
            )
        stage_result["graph_gain_validation_pr_auc"] = {
            model_name: fitted[(model_name, True)]["validation_pr_auc"]
            - fitted[(model_name, False)]["validation_pr_auc"]
            for model_name in ("logistic_regression", "random_forest", "xgboost")
            if (model_name, True) in fitted and (model_name, False) in fitted
        }
        best_core = max(
            fitted[(model_name, False)]["validation_pr_auc"]
            for model_name in ("logistic_regression", "random_forest", "xgboost")
        )
        best_graph = max(
            (
                fitted[(model_name, True)]["validation_pr_auc"]
                for model_name in ("logistic_regression", "random_forest", "xgboost")
                if (model_name, True) in fitted
            ),
            default=float("nan"),
        )
        stage_result["best_graph_vs_core_validation_pr_auc_delta"] = (
            float(best_graph - best_core) if np.isfinite(best_graph) else None
        )
        baseline = rules_baseline_scores(test)
        stage_result["rules_baseline"] = evaluate(
            test["target"].to_numpy(), baseline, threshold=0.5
        )
        stage_result["rules_baseline"]["score_type"] = "binary_rule_flag_not_probability"

        if artifact_dir is not None:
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

    if artifact_dir is not None:
        report_path = artifact_dir / "evaluation.json"
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def run_multi_seed_experiment(
    *,
    trade_count: int = 15_600,
    seeds: list[int] | tuple[int, ...] = (42, 43, 44, 45, 46),
    artifact_seed: int = 42,
    artifact_dir: Path = DEFAULT_ARTIFACT_DIR,
) -> dict[str, Any]:
    """Evaluate five or more data seeds and retain graph inputs on repeatable validation gain."""
    seeds = list(dict.fromkeys(seeds))
    if len(seeds) < 5:
        raise ValueError("At least five distinct seeds are required")
    if artifact_seed not in seeds:
        raise ValueError("artifact_seed must be included in the evaluated seeds")

    reports = [
        run_experiment(
            trade_count=trade_count,
            seed=seed,
            artifact_dir=None,
            include_shap=False,
        )
        for seed in seeds
    ]
    stage_summaries: dict[str, Any] = {}
    graph_allowed: dict[str, bool] = {}
    for stage in STAGES:
        deltas = [
            report["stages"][stage]["best_graph_vs_core_validation_pr_auc_delta"]
            for report in reports
        ]
        positive_count = sum(delta is not None and delta > 0 for delta in deltas)
        mean_delta = float(np.mean([delta for delta in deltas if delta is not None]))
        graph_allowed[stage] = positive_count >= int(np.ceil(0.8 * len(seeds))) and mean_delta > 0

        candidate_names = sorted(reports[0]["stages"][stage]["test_candidates"])
        model_summaries = {
            name: summarize_seed_metrics(
                [report["stages"][stage]["test_candidates"][name] for report in reports]
            )
            for name in candidate_names
        }
        selected_metrics = [report["stages"][stage]["test_results"] for report in reports]
        rules_metrics = [report["stages"][stage]["rules_baseline"] for report in reports]
        stage_summaries[stage] = {
            "rules_baseline": summarize_seed_metrics(rules_metrics),
            "models": model_summaries,
            "validation_graph_gain": {
                "best_graph_vs_best_core_delta_by_seed": deltas,
                "positive_seeds": positive_count,
                "total_seeds": len(seeds),
                "mean_delta": mean_delta,
                "retain_graph_features": graph_allowed[stage],
                "rule": (
                    "Keep graph features only with positive validation gain on at least 80% "
                    "of seeds and positive mean gain."
                ),
            },
            "validation_selected_model_test_summary": summarize_seed_metrics(selected_metrics),
            "selected_model_by_seed": [report["stages"][stage]["selected"] for report in reports],
        }

    # Refit only the canonical artifact seed after the cross-seed graph decision.
    artifact_report = run_experiment(
        trade_count=trade_count,
        seed=artifact_seed,
        artifact_dir=artifact_dir,
        graph_allowed_by_stage=graph_allowed,
        include_shap=False,
    )
    aggregate = {
        "synthetic_only": True,
        "trade_count_per_seed": trade_count,
        "seeds": seeds,
        "artifact_seed": artifact_seed,
        "graph_retention_rule": (
            "Validation gain positive on at least 80% of seeds and positive mean gain."
        ),
        "stages": stage_summaries,
        "per_seed_runs": reports,
        "serving_artifacts": {
            stage: artifact_report["stages"][stage]["selected"] for stage in STAGES
        },
    }
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "evaluation.json").write_text(json.dumps(aggregate, indent=2), encoding="utf-8")
    return aggregate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trades", type=int, default=15_600)
    parser.add_argument("--seeds", type=int, nargs="+", default=[42, 43, 44, 45, 46])
    parser.add_argument("--artifact-seed", type=int, default=42)
    parser.add_argument("--artifact-dir", type=Path, default=DEFAULT_ARTIFACT_DIR)
    args = parser.parse_args()
    report = run_multi_seed_experiment(
        trade_count=args.trades,
        seeds=args.seeds,
        artifact_seed=args.artifact_seed,
        artifact_dir=args.artifact_dir,
    )
    print(f"Synthetic multi-seed evaluation: {report['seeds']}")
    for stage, result in report["stages"].items():
        baseline = result["rules_baseline"]
        print(
            f"{stage}: rules PR-AUC={baseline['pr_auc']['mean']:.3f} "
            f"(+/- {baseline['pr_auc']['sample_std']:.3f})"
        )
        for candidate, metrics in result["models"].items():
            print(
                f"  {candidate}: PR-AUC={metrics['pr_auc']['mean']:.3f} "
                f"(+/- {metrics['pr_auc']['sample_std']:.3f}), "
                f"F1={metrics['f1']['mean']:.3f} (+/- {metrics['f1']['sample_std']:.3f}), "
                f"Brier={metrics['brier_score']['mean']:.3f} "
                f"(+/- {metrics['brier_score']['sample_std']:.3f})"
            )
        print(
            f"  graph features retained: {result['validation_graph_gain']['retain_graph_features']}"
        )
    print(f"Detailed report: {args.artifact_dir / 'evaluation.json'}")


if __name__ == "__main__":
    main()
