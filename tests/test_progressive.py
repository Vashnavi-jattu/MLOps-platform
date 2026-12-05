"""Progressive canary stages, gates, and automatic rollback (MF-062, MF-065)."""

import pytest

from mlops_platform.deployments import RolloutStatus
from mlops_platform.errors import LifecycleError
from mlops_platform.monitoring import VersionStats
from mlops_platform.progressive import CanaryPolicy, ProgressiveRollout, evaluate_gates
from mlops_platform.store import PlatformStore


def stats(requests=50.0, error_rate=0.0, p95=40.0):
    return VersionStats("mlops-b", requests, requests / 30, error_rate, 20.0, p95)


class FakeGateway:
    def __init__(self):
        self.routes = []

    def route(self, route):
        self.routes.append((route.champion, route.challenger, route.challenger_percent))
        return route


class FakeBackend:
    def rollout_status(self, name):
        return RolloutStatus("complete", "Rolled out: 2/2 ready, 2 updated.")


class FakePrometheus:
    def __init__(self, results):
        self.results = list(results)

    def compare_apps(self, apps, window):
        return [self.results.pop(0)]


@pytest.fixture
def store(tmp_path):
    store = PlatformStore(tmp_path / "p.db")
    for version in ("1", "2"):
        record = store.create_deployment("churn", version, backend="kubernetes")
        store.update_deployment(
            record.id, status="healthy", container_name=f"mlops-{version}"
        )
    return store


def rollout(store, results, monkeypatch, verified=True):
    gateway = FakeGateway()
    engine = ProgressiveRollout(
        store,
        gateway=gateway,
        backend=FakeBackend(),
        prometheus=FakePrometheus(results),
        sleep=lambda s: None,
        log=lambda m: None,
    )
    monkeypatch.setattr(engine, "_verify_champion_only", lambda version: verified)
    ids = [
        d.id for d in sorted(store.list_deployments(), key=lambda d: d.model_version)
    ]
    return engine, gateway, ids


def test_policy_validation():
    assert CanaryPolicy().stages == (10, 25, 50, 100)
    for stages in [(), (10, 5, 100), (0, 100), (10, 50)]:
        with pytest.raises(LifecycleError):
            CanaryPolicy(stages=stages)


def test_gates_report_each_check():
    policy = CanaryPolicy()
    checks = evaluate_gates(
        policy, True, "ok", stats(requests=3, error_rate=0.1, p95=900)
    )
    assert [c["passed"] for c in checks] == [True, False, False, False]
    assert "10.00% 5xx" in checks[2]["detail"]
    assert (
        evaluate_gates(policy, True, "ok", stats(p95=None))[3]["detail"]
        == "no latency data"
    )


def test_healthy_challenger_moves_through_every_stage(store, monkeypatch):
    engine, gateway, (champion, challenger) = rollout(store, [stats()] * 4, monkeypatch)
    run = engine.run(champion, challenger, CanaryPolicy())

    assert run.status == "promoted"
    assert [s.percent for s in run.stages] == [10, 25, 50, 100]
    assert [r[2] for r in gateway.routes] == [10, 25, 50, 100, 0]
    assert gateway.routes[-1][:2] == ("mlops-2", None)  # challenger alone
    saved = engine.history()[0]
    assert saved["status"] == "promoted" and len(saved["stages"]) == 4


def test_failing_gate_rolls_back_to_the_champion(store, monkeypatch):
    results = [stats(), stats(error_rate=0.3)]
    engine, gateway, (champion, challenger) = rollout(store, results, monkeypatch)
    run = engine.run(champion, challenger, CanaryPolicy())

    assert run.status == "rolled_back"
    assert [s.percent for s in run.stages] == [10, 25]
    assert run.failure_reason.startswith("Stage 25%: error_rate (30.00% 5xx")
    assert gateway.routes[-1] == ("mlops-1", None, 0)
    assert run.recovery_seconds is not None
    assert engine.history()[0]["failure_reason"] == run.failure_reason


def test_unverified_rollback_is_flagged(store, monkeypatch):
    engine, _, (champion, challenger) = rollout(
        store, [stats(requests=0)], monkeypatch, verified=False
    )
    run = engine.run(champion, challenger, CanaryPolicy())
    assert run.status == "rollback_unverified"


def test_only_healthy_kubernetes_deployments_take_part(store, monkeypatch):
    engine, _, (champion, _) = rollout(store, [], monkeypatch)
    docker = store.create_deployment("churn", "3")
    with pytest.raises(LifecycleError, match="Kubernetes"):
        engine.run(champion, docker.id, CanaryPolicy())
