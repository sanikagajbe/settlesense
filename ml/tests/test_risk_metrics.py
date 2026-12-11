import numpy as np
from ml.train_risk import choose_threshold, evaluate


def test_evaluation_reports_ranking_class_and_calibration_metrics() -> None:
    target = np.array([0, 0, 1, 1, 0, 1])
    probabilities = np.array([0.05, 0.2, 0.75, 0.9, 0.4, 0.6])
    result = evaluate(target, probabilities, threshold=0.5)

    assert result["pr_auc"] > 0.9
    assert result["roc_auc"] > 0.9
    assert result["recall"] == 1.0
    assert result["false_positive_rate"] == 0.0
    assert result["brier_score"] >= 0
    assert 0 <= result["expected_calibration_error"] <= 1
    assert result["confusion_matrix"] == {"tn": 3, "fp": 0, "fn": 0, "tp": 3}


def test_threshold_is_selected_from_validation_probabilities() -> None:
    target = np.array([0, 0, 1, 1])
    probabilities = np.array([0.1, 0.3, 0.7, 0.9])

    threshold = choose_threshold(target, probabilities)

    assert 0.3 <= threshold <= 0.7
