"""Train two configurations, compare them, and restore their artifacts (MF-019).

Usage: python scripts/compare_experiments.py [CONFIG]   (default examples/mlops.yaml)

1. Trains the configured models with the config's hyperparameters.
2. Trains them again with a regularized, class-balanced variant.
3. Prints every run in the experiment, best test ROC-AUC first.
4. Restores each new run's logged model and bundle from MLflow and checks
   that re-evaluating them on the same test rows reproduces the logged
   metrics.

Then open the MLflow UI, select the runs, and press "Compare".
"""

import sys
from pathlib import Path

from mlops_platform.config import HyperparameterSettings, load_config
from mlops_platform.evaluation import evaluate_pipeline
from mlops_platform.experiments import (
    format_comparison,
    list_runs,
    restore_bundle,
    restore_model,
)
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.training import run_training

VARIANT = HyperparameterSettings.model_validate(
    {
        "logistic_regression": {"C": 0.1, "class_weight": "balanced"},
        "random_forest": {
            "n_estimators": 300,
            "max_depth": 8,
            "min_samples_leaf": 3,
            "class_weight": "balanced",
        },
    }
)


def main(argv: list[str]) -> int:
    config_path = Path(argv[1] if len(argv) > 1 else "examples/mlops.yaml")
    baseline = load_config(config_path)
    variant = baseline.model_copy(
        update={
            "training": baseline.training.model_copy(
                update={"hyperparameters": VARIANT}
            )
        }
    )
    results = [
        run_training(config, config_path=config_path) for config in (baseline, variant)
    ]
    uri = baseline.tracking.tracking_uri
    print(format_comparison(list_runs(uri, baseline.tracking.experiment_name)))

    features = feature_spec_from_schema()
    X, y = load_dataset(baseline.dataset.path, baseline.dataset.target, features)
    training = baseline.training
    splits = split_dataset(
        X,
        y,
        test_size=training.test_size,
        validation_size=training.validation_size,
        random_seed=training.random_seed,
    )
    failures = 0
    for result in results:
        for run in result.runs:
            for source, pipeline in (
                ("model", restore_model(uri, run.run_id)),
                ("bundle", restore_bundle(uri, run.run_id).pipeline),
            ):
                metrics = evaluate_pipeline(pipeline, splits.X_test, splits.y_test)
                matches = metrics == run.test_metrics
                failures += not matches
                state = "OK" if matches else "MISMATCH"
                print(f"restore {run.run_id[:12]} {source:6} {state}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
