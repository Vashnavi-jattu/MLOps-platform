"""Progressive canary releases with health gates and automatic rollback.

MF-062: traffic moves to the challenger in configured stages (10, 25, 50,
100 percent by default). After each stage settles for an observation
window, gates check the challenger:

- its Kubernetes rollout is complete (every replica ready),
- it answered at least ``min_requests`` predictions in the window,
- its 5xx error rate is at most ``max_error_rate``,
- its P95 latency is at most ``max_p95_ms``.

MF-065: if any gate fails, the gateway is immediately set back to 100%
champion, the run records which gate failed and why, and it measures the
recovery time: from detecting the failure until predictions through the
gateway come only from the champion again.

Every run and stage is stored in the platform database (``canary_runs``).
"""

import json
import time
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import uuid4

from mlops_platform.canary import GATEWAY_URL, CanaryGateway, Route
from mlops_platform.errors import LifecycleError
from mlops_platform.kubernetes import KubernetesBackend
from mlops_platform.monitoring import Prometheus, VersionStats
from mlops_platform.store import DeploymentRecord, PlatformStore, utc_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS canary_runs (
    id TEXT PRIMARY KEY,
    champion_deployment TEXT NOT NULL,
    challenger_deployment TEXT NOT NULL,
    status TEXT NOT NULL,
    policy TEXT NOT NULL,
    stages TEXT NOT NULL DEFAULT '[]',
    failure_reason TEXT,
    recovery_seconds REAL,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
"""


@dataclass(frozen=True)
class CanaryPolicy:
    stages: tuple[int, ...] = (10, 25, 50, 100)
    window_seconds: int = 30
    max_error_rate: float = 0.02
    max_p95_ms: float = 500.0
    min_requests: int = 10

    def __post_init__(self) -> None:
        if not self.stages or list(self.stages) != sorted(set(self.stages)):
            raise LifecycleError(
                "Stages must be increasing percentages, e.g. 10,25,50,100."
            )
        if self.stages[0] <= 0 or self.stages[-1] != 100:
            raise LifecycleError("Stages must start above 0 and end at 100.")


@dataclass
class StageResult:
    percent: int
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    challenger: dict[str, Any] | None = None
    started_at: str = field(default_factory=utc_now)


@dataclass
class CanaryRun:
    id: str
    champion_deployment: str
    challenger_deployment: str
    status: str
    policy: dict[str, Any]
    stages: list[StageResult]
    failure_reason: str | None = None
    recovery_seconds: float | None = None
    started_at: str = field(default_factory=utc_now)
    finished_at: str | None = None


def evaluate_gates(
    policy: CanaryPolicy,
    rollout_complete: bool,
    rollout_detail: str,
    stats: VersionStats,
) -> list[dict[str, Any]]:
    """Each gate with pass/fail and the measured value (pure; unit-tested)."""
    checks = [
        {"gate": "rollout", "passed": rollout_complete, "detail": rollout_detail},
        {
            "gate": "traffic",
            "passed": stats.requests >= policy.min_requests,
            "detail": f"{stats.requests:.0f} requests (minimum {policy.min_requests})",
        },
    ]
    error_rate = stats.error_rate or 0.0
    checks.append(
        {
            "gate": "error_rate",
            "passed": error_rate <= policy.max_error_rate,
            "detail": f"{error_rate:.2%} 5xx (maximum {policy.max_error_rate:.2%})",
        }
    )
    p95 = stats.p95_ms
    checks.append(
        {
            "gate": "p95_latency",
            "passed": p95 is not None and p95 <= policy.max_p95_ms,
            "detail": (
                "no latency data"
                if p95 is None
                else f"P95 {p95:.0f} ms (maximum {policy.max_p95_ms:.0f} ms)"
            ),
        }
    )
    return checks


class ProgressiveRollout:
    def __init__(
        self,
        store: PlatformStore,
        gateway: CanaryGateway | None = None,
        backend: KubernetesBackend | None = None,
        prometheus: Prometheus | None = None,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print,
    ) -> None:
        self.store = store
        self.gateway = gateway or CanaryGateway()
        self.backend = backend or KubernetesBackend()
        self.prometheus = prometheus or Prometheus()
        self.sleep = sleep
        self.log = log
        with store._tx() as db:
            db.executescript(SCHEMA)

    def run(
        self, champion_id: str, challenger_id: str, policy: CanaryPolicy
    ) -> CanaryRun:
        champion = self._kubernetes_deployment(champion_id)
        challenger = self._kubernetes_deployment(challenger_id)
        run = CanaryRun(
            id=uuid4().hex[:12],
            champion_deployment=champion.id,
            challenger_deployment=challenger.id,
            status="running",
            policy=asdict(policy),
            stages=[],
        )
        self._save(run)
        champion_svc, challenger_svc = (
            str(champion.container_name),
            str(challenger.container_name),
        )
        for percent in policy.stages:
            self.log(f"Stage {percent}%: routing to {challenger_svc}")
            self.gateway.route(Route(champion_svc, challenger_svc, percent))
            self.sleep(policy.window_seconds)
            rollout = self.backend.rollout_status(challenger_svc)
            stats = self.prometheus.compare_apps(
                [challenger_svc], window=f"{policy.window_seconds}s"
            )[0]
            checks = evaluate_gates(
                policy, rollout.state == "complete", rollout.detail, stats
            )
            stage = StageResult(
                percent=percent,
                passed=all(check["passed"] for check in checks),
                checks=checks,
                challenger=asdict(stats),
            )
            run.stages.append(stage)
            self._save(run)
            for check in checks:
                self.log(
                    f"  {'PASS' if check['passed'] else 'FAIL'} {check['gate']}: {check['detail']}"
                )
            if not stage.passed:
                failed = [c for c in checks if not c["passed"]]
                run.failure_reason = f"Stage {percent}%: " + "; ".join(
                    f"{c['gate']} ({c['detail']})" for c in failed
                )
                self._roll_back(run, champion_svc, champion.model_version)
                return run
        # Every stage passed: the challenger now takes all traffic alone.
        self.gateway.route(Route(challenger_svc, None, 0))
        run.status = "promoted"
        run.finished_at = utc_now()
        self._save(run)
        self.log(f"Promoted: {challenger_svc} now serves 100% of gateway traffic.")
        return run

    def _roll_back(
        self, run: CanaryRun, champion_svc: str, champion_version: str
    ) -> None:
        """Send all traffic to the champion and time the recovery (MF-065)."""
        detected = time.monotonic()
        self.log(f"Rolling back: {run.failure_reason}")
        self.gateway.route(Route(champion_svc, None, 0))
        verified = self._verify_champion_only(champion_version)
        run.recovery_seconds = round(time.monotonic() - detected, 2)
        run.status = "rolled_back" if verified else "rollback_unverified"
        run.finished_at = utc_now()
        self._save(run)
        self.log(
            f"Rolled back in {run.recovery_seconds} s; champion-only traffic "
            f"{'verified' if verified else 'NOT verified'}."
        )

    def _verify_champion_only(self, version: str, checks: int = 20) -> bool:
        """``checks`` consecutive gateway predictions must come from the champion."""
        body = json.dumps({"instances": [VERIFY_INSTANCE]}).encode()
        for _ in range(checks):
            request = urllib.request.Request(
                f"{GATEWAY_URL}/predict",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    if json.loads(response.read())["model_version"] != version:
                        return False
            except (OSError, ValueError, KeyError):
                return False
        return True

    def history(self) -> list[dict[str, Any]]:
        with self.store._tx() as db:
            rows = db.execute(
                "SELECT * FROM canary_runs ORDER BY started_at DESC"
            ).fetchall()
        result = []
        for row in rows:
            values = dict(row)
            values["policy"] = json.loads(values["policy"])
            values["stages"] = json.loads(values["stages"])
            result.append(values)
        return result

    def _kubernetes_deployment(self, deployment_id: str) -> DeploymentRecord:
        record = self.store.get_deployment(deployment_id)
        if record.backend != "kubernetes" or record.status != "healthy":
            raise LifecycleError(
                f"Deployment {deployment_id} must be a healthy Kubernetes deployment "
                f"(it is {record.backend}, {record.status})."
            )
        return record

    def _save(self, run: CanaryRun) -> None:
        with self.store._tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO canary_runs (id, champion_deployment, "
                "challenger_deployment, status, policy, stages, failure_reason, "
                "recovery_seconds, started_at, finished_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run.id,
                    run.champion_deployment,
                    run.challenger_deployment,
                    run.status,
                    json.dumps(run.policy),
                    json.dumps([asdict(stage) for stage in run.stages]),
                    run.failure_reason,
                    run.recovery_seconds,
                    run.started_at,
                    run.finished_at,
                ),
            )


VERIFY_INSTANCE = {
    "Call Failure": 8, "Complains": 0, "Subscription Length": 38, "Charge Amount": 0,
    "Seconds of Use": 4370, "Frequency of use": 71, "Frequency of SMS": 5,
    "Distinct Called Numbers": 17, "Age Group": 3, "Tariff Plan": 1, "Status": 1,
    "Age": 30, "Customer Value": 197.64,
}  # fmt: skip
