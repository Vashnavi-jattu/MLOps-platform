"""Train configured models and record each one as an MLflow run (MF-017/018).

This is the shared core service behind the future ``mlops train`` command
(MF-026) and the control API. Each configured model gets its own MLflow run
so runs can be compared side by side in the tracking UI.
"""

import logging
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import mlflow
import mlflow.sklearn
from mlflow.models import infer_signature

from mlops_platform.config import ModelName, ProjectConfig
from mlops_platform.drift import REFERENCE_ARTIFACT, build_reference
from mlops_platform.errors import MLOPsError
from mlops_platform.evaluation import (
    EvaluationMetrics,
    evaluate_pipeline,
    positive_scores,
    roc_curve_points,
)
from mlops_platform.models import TrainedModel, model_params, train_model
from mlops_platform.preprocessing import (
    DatasetSplits,
    FeatureSpec,
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.reproducibility import (
    environment_metadata,
    file_sha256,
    git_metadata,
)
from mlops_platform.serialization import save_model_bundle
from mlops_platform.tracking import (
    BUNDLE_ARTIFACT_PATH,
    MODEL_ARTIFACT_PATH,
    configure_tracking,
    log_confusion_matrix,
    log_lineage,
    log_metrics,
    log_roc_curve,
    tag,
)

logger = logging.getLogger(__name__)


class TrainingError(MLOPsError):
    """A model failed to train; its MLflow run is marked FAILED."""

    code = "training_failed"


@dataclass(frozen=True)
class RunResult:
    """Outcome of one model's tracked training run."""

    run_id: str
    model_name: ModelName
    status: str
    duration_seconds: float
    test_metrics: EvaluationMetrics
    validation_metrics: EvaluationMetrics | None
    artifact_uri: str


@dataclass(frozen=True)
class TrainingResult:
    session_id: str
    experiment_id: str
    dataset_sha256: str
    runs: list[RunResult] = field(default_factory=list)


def run_training(
    config: ProjectConfig,
    *,
    config_path: Path | None = None,
    seed_override: int | None = None,
) -> TrainingResult:
    """Validate data, train every configured model, and log each run."""
    seed = config.training.random_seed if seed_override is None else seed_override
    features = feature_spec_from_schema()
    X, y = load_dataset(config.dataset.path, config.dataset.target, features)
    splits = split_dataset(
        X,
        y,
        test_size=config.training.test_size,
        validation_size=config.training.validation_size,
        random_seed=seed,
    )
    dataset_sha256 = file_sha256(config.dataset.path)
    experiment_id = configure_tracking(
        config.tracking.tracking_uri, config.tracking.experiment_name
    )
    # Group the runs from one invocation so they can be compared together.
    session_id = uuid4().hex
    # Record the commit of the platform code that trained the model.
    git = git_metadata(Path(__file__).resolve().parent)
    config_text = config_path.read_text("utf-8") if config_path else None

    result = TrainingResult(session_id, experiment_id, dataset_sha256)
    for name in config.training.models:
        result.runs.append(
            _train_and_log(
                name,
                config,
                features,
                splits,
                seed=seed,
                session_id=session_id,
                dataset_sha256=dataset_sha256,
                git=git,
                config_text=config_text,
            )
        )
    return result


def _train_and_log(
    name: ModelName,
    config: ProjectConfig,
    features: FeatureSpec,
    splits: DatasetSplits,
    *,
    seed: int,
    session_id: str,
    dataset_sha256: str,
    git: dict[str, str | bool],
    config_text: str | None,
) -> RunResult:
    started = time.perf_counter()
    with mlflow.start_run(run_name=f"{config.project.name}-{name}") as run:
        mlflow.set_tags(
            {
                tag("project"): config.project.name,
                tag("model"): name,
                tag("session_id"): session_id,
            }
        )
        log_lineage(
            git=git,
            dataset_path=config.dataset.path,
            dataset_sha256=dataset_sha256,
            random_seed=seed,
            environment=environment_metadata(),
            config_text=config_text,
        )
        mlflow.log_params(
            {
                "model": name,
                "random_seed": seed,
                "test_size": config.training.test_size,
                "validation_size": config.training.validation_size,
                "target": config.dataset.target,
                "train_rows": len(splits.X_train),
                **{
                    f"model.{key}": value
                    for key, value in model_params(
                        name, config.training.hyperparameters
                    ).items()
                },
            }
        )
        try:
            trained = train_model(
                name,
                features,
                config.training.hyperparameters,
                seed,
                splits.X_train,
                splits.y_train,
            )
            validation = None
            if not splits.X_validation.empty:
                validation = evaluate_pipeline(
                    trained.pipeline, splits.X_validation, splits.y_validation
                )
                log_metrics("validation", validation)
                log_confusion_matrix(validation, "validation")
            test = evaluate_pipeline(trained.pipeline, splits.X_test, splits.y_test)
            log_metrics("test", test)
            log_confusion_matrix(test, "test")
            log_roc_curve(
                roc_curve_points(trained.pipeline, splits.X_test, splits.y_test),
                "test",
            )
            model_uri = _log_model(
                trained, features, splits, seed, dataset_sha256, test
            )
            # Reference distributions for drift monitoring (MF-066).
            mlflow.log_dict(
                build_reference(
                    splits.X_train,
                    splits.y_train,
                    features,
                    config.dataset.target,
                    holdout_probabilities=positive_scores(
                        trained.pipeline, splits.X_test
                    ),
                    dataset_sha256=dataset_sha256,
                ),
                REFERENCE_ARTIFACT,
            )
        except Exception as exc:
            duration = time.perf_counter() - started
            mlflow.log_metric("duration_seconds", duration)
            # Record only the error type; messages may contain sensitive data.
            mlflow.set_tags(
                {tag("status"): "failed", tag("error_type"): type(exc).__name__}
            )
            mlflow.end_run(status="FAILED")
            logger.exception("Training run failed")
            raise TrainingError(
                f"Training '{name}' failed; see MLflow run {run.info.run_id}."
            ) from exc

        duration = time.perf_counter() - started
        mlflow.log_metric("duration_seconds", duration)
        mlflow.set_tag(tag("status"), "finished")
    logger.info("Training run finished", extra={"project_name": config.project.name})
    return RunResult(
        run_id=run.info.run_id,
        model_name=name,
        status="FINISHED",
        duration_seconds=duration,
        test_metrics=test,
        validation_metrics=validation,
        artifact_uri=model_uri,
    )


def _log_model(
    trained: TrainedModel,
    features: FeatureSpec,
    splits: DatasetSplits,
    seed: int,
    dataset_sha256: str,
    test: EvaluationMetrics,
) -> str:
    """Log the MLflow model and MF-014 bundle; return the model's URI.

    MLflow 3 stores models as "logged models" outside the run's artifact
    folder, so the returned ``models:/<model_id>`` URI (also saved as the
    ``mlops.model_uri`` run tag) is the reliable way to load the model again.
    """
    example = splits.X_train.head(5)
    signature = infer_signature(example, trained.pipeline.predict(example))
    info = mlflow.sklearn.log_model(
        trained.pipeline,
        name=MODEL_ARTIFACT_PATH,
        signature=signature,
        input_example=example,
        serialization_format="cloudpickle",
    )
    with tempfile.TemporaryDirectory() as tmp:
        bundle = save_model_bundle(
            Path(tmp) / BUNDLE_ARTIFACT_PATH,
            trained.pipeline,
            model_name=trained.name,
            params=trained.params,
            random_seed=seed,
            dataset_sha256=dataset_sha256,
            features=list(features.all_features),
            metrics={"test": test.scalar_metrics()},
        )
        mlflow.log_artifacts(str(bundle), BUNDLE_ARTIFACT_PATH)
    model_uri: str = info.model_uri
    mlflow.set_tag(tag("model_uri"), model_uri)
    return model_uri
