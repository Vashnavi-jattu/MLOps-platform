"""Reference distributions and input drift (MF-066 to MF-068).

**Reference (MF-066).** At training time, every run saves
``monitoring/reference.json``: for each feature, bin edges and the share of
training rows in each bin (numeric features use up to 10 quantile bins;
coded features use their categories), plus summary statistics; the target's
schema and class balance; the distribution of predicted probabilities on
held-out rows; and the dataset version (SHA256) and row count.

**Drift metric (MF-068).** For each feature, the Population Stability Index
compares live bin shares ``a`` with reference shares ``e``::

    PSI = sum((a_i - e_i) * ln(a_i / e_i))

with every share floored at 0.0001 so empty bins stay finite. The usual
reading, used as thresholds here:

- PSI < 0.1: stable;
- 0.1 <= PSI < 0.25: moderate shift (warning);
- PSI >= 0.25: significant shift (drift).

A check needs at least ``MIN_SAMPLES`` live rows; with fewer, features are
reported as ``insufficient_data`` instead of guessing.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

from mlops_platform.preprocessing import FeatureSpec

REFERENCE_ARTIFACT = "monitoring/reference.json"
NUMERIC_BINS = 10
PROBABILITY_EDGES = [round(i / 10, 1) for i in range(11)]
WARNING_PSI = 0.1
DRIFT_PSI = 0.25
MIN_SAMPLES = 100
EPSILON = 1e-4


def build_reference(
    X_train: pd.DataFrame,
    y_train: pd.Series,
    features: FeatureSpec,
    target: str,
    *,
    holdout_probabilities: np.ndarray | None,
    dataset_sha256: str,
) -> dict[str, Any]:
    """Summaries of the training data for later drift checks."""
    reference_features: dict[str, Any] = {}
    for name in features.numeric:
        values = X_train[name].astype(float)
        edges = numeric_edges(values)
        reference_features[name] = {
            "kind": "numeric",
            "edges": edges,
            "proportions": proportions(bin_numeric(values, edges), len(edges) + 1),
            "stats": {
                "mean": float(values.mean()),
                "std": float(values.std(ddof=0)),
                "min": float(values.min()),
                "p25": float(values.quantile(0.25)),
                "p50": float(values.quantile(0.5)),
                "p75": float(values.quantile(0.75)),
                "max": float(values.max()),
            },
        }
    for name in features.categorical:
        codes = X_train[name].astype(str)
        categories = sorted(codes.unique().tolist())
        counts = codes.value_counts()
        reference_features[name] = {
            "kind": "categorical",
            "categories": categories,
            "proportions": [float(counts[c] / len(codes)) for c in categories],
        }
    classes = sorted(int(c) for c in y_train.unique())
    reference: dict[str, Any] = {
        "format_version": 1,
        "created_at": datetime.now(UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "dataset": {
            "sha256": dataset_sha256,
            "rows": int(len(X_train)),
            "split": "train",
        },
        "features": reference_features,
        "target": {
            "name": target,
            "type": "binary" if len(classes) == 2 else "multiclass",
            "classes": classes,
            "proportions": {str(c): float((y_train == c).mean()) for c in classes},
        },
        "thresholds": {"warning_psi": WARNING_PSI, "drift_psi": DRIFT_PSI},
    }
    if holdout_probabilities is not None:
        probabilities = np.asarray(holdout_probabilities, dtype=float)
        reference["predictions"] = {
            "edges": PROBABILITY_EDGES[1:-1],
            "proportions": proportions(
                bin_numeric(pd.Series(probabilities), PROBABILITY_EDGES[1:-1]),
                len(PROBABILITY_EDGES) - 1,
            ),
            "mean_probability": float(probabilities.mean()),
            "positive_rate": float((probabilities >= 0.5).mean()),
            "rows": int(len(probabilities)),
        }
    return reference


def numeric_edges(values: pd.Series, bins: int = NUMERIC_BINS) -> list[float]:
    """Interior bin edges at training quantiles (duplicates removed)."""
    quantiles = np.quantile(
        values.to_numpy(dtype=float), np.linspace(0, 1, bins + 1)[1:-1]
    )
    return sorted({float(q) for q in quantiles})


def bin_numeric(values: pd.Series, edges: list[float]) -> np.ndarray:
    """Bin index for each value; bin i holds values in (edge[i-1], edge[i]]."""
    result: np.ndarray = np.searchsorted(
        np.asarray(edges), values.to_numpy(dtype=float), side="left"
    )
    return result


def bin_index(value: float, edges: list[float]) -> int:
    """The bin for one value (same rule as ``bin_numeric``)."""
    return int(np.searchsorted(np.asarray(edges), value, side="left"))


def proportions(bins: np.ndarray, size: int) -> list[float]:
    counts = np.bincount(bins, minlength=size)[:size]
    total = counts.sum()
    return [float(c / total) if total else 0.0 for c in counts]


def psi(reference: list[float], live: list[float]) -> float:
    """Population Stability Index between two share vectors of equal length."""
    if len(reference) != len(live):
        raise ValueError("Reference and live distributions need the same bins.")
    total = 0.0
    for expected, actual in zip(reference, live, strict=True):
        e, a = max(expected, EPSILON), max(actual, EPSILON)
        total += (a - e) * math.log(a / e)
    return total


def classify(value: float | None) -> str:
    if value is None:
        return "insufficient_data"
    if value >= DRIFT_PSI:
        return "drift"
    if value >= WARNING_PSI:
        return "warning"
    return "stable"


@dataclass(frozen=True)
class FeatureDrift:
    feature: str
    psi: float | None
    status: str
    live_samples: int


def feature_drift(
    reference: dict[str, Any], live_counts: dict[str, list[int]]
) -> list[FeatureDrift]:
    """PSI and status per feature from live bin counts (MF-068)."""
    results = []
    for name, spec in reference["features"].items():
        counts = live_counts.get(name, [])
        samples = int(sum(counts))
        value = None
        if samples >= MIN_SAMPLES and len(counts) == len(spec["proportions"]):
            value = round(psi(spec["proportions"], [c / samples for c in counts]), 4)
        results.append(FeatureDrift(name, value, classify(value), samples))
    return results


def overall_status(results: list[FeatureDrift]) -> str:
    statuses = {r.status for r in results}
    for status in ("drift", "warning", "stable"):
        if status in statuses:
            return status
    return "insufficient_data"
