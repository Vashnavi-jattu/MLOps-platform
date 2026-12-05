"""Prometheus queries for version comparison (MF-063), with a fake server."""

import json

import pytest

from mlops_platform.errors import ServiceUnavailableError
from mlops_platform.monitoring import Prometheus


class FakeResponse:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def result(values):
    return {
        "data": {
            "result": [
                {"metric": {"model_version": v}, "value": [0, str(x)]}
                for v, x in values.items()
            ]
        }
    }


def test_compare_versions_builds_bounded_queries(monkeypatch):
    queries = []

    def fake_urlopen(url, timeout):
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(url).query)["query"][0]
        queries.append(query)
        if "histogram_quantile(0.95" in query:
            return FakeResponse(result({"1": 40.0, "2": 120.0}))
        if "histogram_quantile(0.5" in query:
            return FakeResponse(result({"1": 20.0, "2": 50.0}))
        if 'status=~"5.."' in query:
            return FakeResponse(result({"1": 0.0, "2": 0.25}))
        if "increase(" in query:
            return FakeResponse(result({"1": 540.0, "2": 60.0}))
        return FakeResponse(result({"1": 9.0, "2": 1.0, "3": float("nan")}))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    stats = Prometheus("http://prom").compare_versions(
        ["1", "2"], window="1m", app="mlops-.*"
    )

    assert [(s.model_version, s.requests, s.requests_per_second) for s in stats] == [
        ("1", 540.0, 9.0),
        ("2", 60.0, 1.0),
    ]
    assert stats[1].error_rate == 0.25 and stats[1].p95_ms == 120.0
    assert all('model_version=~"1|2"' in q and 'app=~"mlops-.*"' in q for q in queries)


def test_unreachable_prometheus_is_a_clear_error(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("refused")

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(ServiceUnavailableError, match="monitoring-up"):
        Prometheus("http://prom").query("up")
