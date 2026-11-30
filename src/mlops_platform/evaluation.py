"""Held-out evaluation metrics (MF-013)."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.pipeline import Pipeline


@dataclass(frozen=True)
class EvaluationMetrics:
    """Binary classification metrics; the positive class is ``1`` (churn).

    ``roc_auc`` is ``None`` when it is undefined, for example when the
    evaluation rows contain only one class. It is never fabricated.
    """

    precision: float
    recall: float
    f1: float
    roc_auc: float | None
    # Rows are actual [0, 1]; columns are predicted [0, 1].
    confusion_matrix: list[list[int]]
    support: int

    def scalar_metrics(self) -> dict[str, float]:
        """Metrics that can be logged as single numbers."""
        values = {"precision": self.precision, "recall": self.recall, "f1": self.f1}
        if self.roc_auc is not None:
            values["roc_auc"] = self.roc_auc
        return values

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        return path


def calculate_metrics(
    y_true: pd.Series | np.ndarray,
    y_pred: np.ndarray,
    y_score: np.ndarray | None = None,
) -> EvaluationMetrics:
    """Calculate metrics from labels, predictions, and positive-class scores."""
    labels = [0, 1]
    matrix = confusion_matrix(y_true, y_pred, labels=labels)
    roc_auc: float | None = None
    if y_score is not None and len(np.unique(y_true)) == 2:
        roc_auc = float(roc_auc_score(y_true, y_score))
    return EvaluationMetrics(
        # zero_division=0 reports 0 instead of warning when nothing is positive.
        precision=float(precision_score(y_true, y_pred, zero_division=0)),
        recall=float(recall_score(y_true, y_pred, zero_division=0)),
        f1=float(f1_score(y_true, y_pred, zero_division=0)),
        roc_auc=roc_auc,
        confusion_matrix=[[int(value) for value in row] for row in matrix],
        support=int(len(y_true)),
    )


def positive_scores(pipeline: Pipeline, X: pd.DataFrame) -> np.ndarray | None:
    """Return churn probabilities when the estimator supports them."""
    if hasattr(pipeline, "predict_proba"):
        scores: np.ndarray = pipeline.predict_proba(X)[:, 1]
        return scores
    return None


def evaluate_pipeline(
    pipeline: Pipeline, X: pd.DataFrame, y: pd.Series
) -> EvaluationMetrics:
    """Evaluate a fitted pipeline on held-out rows without refitting it."""
    return calculate_metrics(y, pipeline.predict(X), positive_scores(pipeline, X))


def roc_curve_points(
    pipeline: Pipeline, X: pd.DataFrame, y: pd.Series
) -> dict[str, list[float]] | None:
    """False/true positive rates for plotting, or ``None`` if undefined."""
    scores = positive_scores(pipeline, X)
    if scores is None or len(np.unique(y)) < 2:
        return None
    fpr, tpr, thresholds = roc_curve(y, scores)
    return {
        "fpr": [float(v) for v in fpr],
        "tpr": [float(v) for v in tpr],
        # The first threshold is +inf, which JSON cannot represent.
        "thresholds": [float(v) if np.isfinite(v) else 1.0 for v in thresholds],
    }
