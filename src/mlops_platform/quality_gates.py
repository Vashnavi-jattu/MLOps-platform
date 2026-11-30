"""Model quality gates and safe promotion (MF-023, MF-024).

``evaluate_quality_gates`` is a pure function: given a candidate version,
an optional baseline (normally the current champion), and the configured
rules, it returns every check with a pass/fail reason. ``promote_version``
applies it before moving the champion alias, so a version that fails any
gate can never replace the current champion.
"""

import json
from dataclasses import asdict, dataclass

import mlflow
from mlflow.exceptions import MlflowException
from mlflow.models import get_model_info

from mlops_platform.config import QualityGateSettings
from mlops_platform.errors import LifecycleError, NotFoundError
from mlops_platform.registry import (
    CHALLENGER,
    CHAMPION,
    ModelVersionDetails,
    get_model_version,
    resolve_alias,
    set_alias,
)
from mlops_platform.tracking import tag


@dataclass(frozen=True)
class GateCheck:
    name: str
    passed: bool
    reason: str


@dataclass(frozen=True)
class GateReport:
    candidate_version: str
    baseline_version: str | None
    checks: list[GateCheck]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> list[str]:
        return [check.reason for check in self.checks if not check.passed]


@dataclass(frozen=True)
class PromotionResult:
    model_name: str
    version: str
    previous_champion: str | None
    report: GateReport


class PromotionRejectedError(LifecycleError):
    """A version failed its quality gates; the champion was not changed."""

    code = "quality_gate_failed"

    def __init__(self, message: str, report: GateReport) -> None:
        super().__init__(message)
        self.report = report


def evaluate_quality_gates(
    candidate: ModelVersionDetails,
    baseline: ModelVersionDetails | None,
    gates: QualityGateSettings,
    *,
    expected_features: list[str],
    candidate_inputs: list[str] | None,
) -> GateReport:
    """Check schema, minimum metrics, and regressions against a baseline."""
    checks: list[GateCheck] = []
    if gates.require_schema_match:
        checks.append(_schema_check(expected_features, candidate_inputs))

    for metric, minimum in sorted(gates.min_metrics.items()):
        value = candidate.metrics.get(metric)
        if value is None:
            checks.append(
                GateCheck(f"min:{metric}", False, f"{metric} was not logged.")
            )
        else:
            passed = value >= minimum
            relation = ">=" if passed else "<"
            checks.append(
                GateCheck(
                    f"min:{metric}",
                    passed,
                    f"{metric} {value:.4f} {relation} minimum {minimum:.4f}.",
                )
            )

    if baseline is None or baseline.version == candidate.version:
        checks.append(
            GateCheck("regression", True, "No baseline version to compare against.")
        )
    else:
        for metric, allowed in sorted(gates.max_regression.items()):
            new = candidate.metrics.get(metric)
            old = baseline.metrics.get(metric)
            if new is None or old is None:
                checks.append(
                    GateCheck(
                        f"regression:{metric}",
                        False,
                        f"{metric} is missing for the candidate or baseline.",
                    )
                )
                continue
            drop = old - new
            passed = drop <= allowed
            checks.append(
                GateCheck(
                    f"regression:{metric}",
                    passed,
                    f"{metric} {new:.4f} vs baseline v{baseline.version} "
                    f"{old:.4f} (drop {max(drop, 0):.4f}, allowed {allowed:.4f}).",
                )
            )
    return GateReport(
        candidate_version=candidate.version,
        baseline_version=baseline.version if baseline else None,
        checks=checks,
    )


def model_input_names(artifact_uri: str) -> list[str] | None:
    """Input column names from a logged model's signature, if it has one."""
    try:
        signature = get_model_info(artifact_uri).signature
    except (MlflowException, OSError):
        return None
    if signature is None or signature.inputs is None:
        return None
    names: list[str] = signature.inputs.input_names()
    return names


def check_version(
    tracking_uri: str,
    model_name: str,
    version: str,
    gates: QualityGateSettings,
    expected_features: list[str],
) -> GateReport:
    """Evaluate a registered version against the configured baseline alias."""
    candidate = get_model_version(tracking_uri, model_name, version)
    try:
        baseline = resolve_alias(tracking_uri, model_name, gates.baseline_alias)
    except NotFoundError:
        baseline = None
    return evaluate_quality_gates(
        candidate,
        baseline,
        gates,
        expected_features=expected_features,
        candidate_inputs=model_input_names(candidate.artifact_uri),
    )


def promote_version(
    tracking_uri: str,
    model_name: str,
    version: str,
    gates: QualityGateSettings,
    expected_features: list[str],
) -> PromotionResult:
    """Make ``version`` champion only if every quality gate passes (MF-024).

    The candidate is first marked as challenger. The gate report is saved on
    the version as tags. If any gate fails, the champion alias is untouched
    and :class:`PromotionRejectedError` lists the reasons.
    """
    report = check_version(tracking_uri, model_name, version, gates, expected_features)
    set_alias(tracking_uri, model_name, CHALLENGER, version, reason="candidate")
    _record_report(tracking_uri, model_name, version, report)
    if not report.passed:
        raise PromotionRejectedError(
            f"Version {version} of '{model_name}' failed quality gates: "
            + " ".join(report.failures),
            report,
        )
    event = set_alias(
        tracking_uri,
        model_name,
        CHAMPION,
        version,
        reason="promoted: quality gates passed",
    )
    return PromotionResult(
        model_name=model_name,
        version=str(version),
        previous_champion=event.previous_version,
        report=report,
    )


def _schema_check(expected: list[str], actual: list[str] | None) -> GateCheck:
    if actual is None:
        return GateCheck("schema", False, "The model has no input signature.")
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing or extra:
        parts = []
        if missing:
            parts.append(f"missing inputs: {', '.join(missing)}")
        if extra:
            parts.append(f"unexpected inputs: {', '.join(extra)}")
        return GateCheck("schema", False, "Signature mismatch; " + "; ".join(parts))
    return GateCheck("schema", True, f"Signature has the {len(expected)} features.")


def _record_report(
    tracking_uri: str, model_name: str, version: str, report: GateReport
) -> None:
    mlflow.set_tracking_uri(tracking_uri)
    client = mlflow.MlflowClient()
    client.set_model_version_tag(
        model_name,
        version,
        tag("quality_gate"),
        "passed" if report.passed else "failed",
    )
    client.set_model_version_tag(
        model_name,
        version,
        tag("quality_gate_checks"),
        json.dumps([asdict(check) for check in report.checks])[:4900],
    )
