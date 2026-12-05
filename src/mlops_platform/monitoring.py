"""Read serving metrics from Prometheus (MF-062, MF-063, MF-065).

Used by the canary gates and by ``mlops canary compare`` to compare model
versions side by side. Everything is computed from the bounded labels the
inference service exports (``app``, ``model_version``, ``endpoint``).
"""

import json
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass

from mlops_platform.errors import ServiceUnavailableError

DEFAULT_PROMETHEUS_URL = "http://127.0.0.1:9090"


@dataclass(frozen=True)
class VersionStats:
    """Serving statistics for one model version over a time window."""

    model_version: str
    requests: float
    requests_per_second: float
    error_rate: float | None
    p50_ms: float | None
    p95_ms: float | None


class Prometheus:
    def __init__(self, url: str | None = None, timeout: float = 5.0) -> None:
        self.url = (
            url or os.environ.get("MLOPS_PROMETHEUS_URL", DEFAULT_PROMETHEUS_URL)
        ).rstrip("/")
        self.timeout = timeout

    def query(self, expression: str) -> dict[str, float]:
        """Run an instant query; map each series' model_version to its value."""
        url = f"{self.url}/api/v1/query?{urllib.parse.urlencode({'query': expression})}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                body = json.loads(response.read())
        except (OSError, ValueError) as exc:
            raise ServiceUnavailableError(
                f"Cannot query Prometheus at {self.url}. Run 'make monitoring-up'."
            ) from exc
        values: dict[str, float] = {}
        for series in body.get("data", {}).get("result", []):
            key = series["metric"].get("model_version", "")
            value = float(series["value"][1])
            if value == value:  # skip NaN (no traffic in the window)
                values[key] = value
        return values

    def compare_versions(
        self, versions: list[str], window: str = "1m", app: str | None = None
    ) -> list[VersionStats]:
        """Request count and rate, 5xx error rate, and P50/P95 per version."""
        selector = 'endpoint="/predict"'
        if app:
            selector += f',app=~"{app}"'
        version_re = "|".join(versions)
        selector += f',model_version=~"{version_re}"'
        rate = f"sum by (model_version) (rate(mlops_inference_requests_total{{{selector}}}[{window}]))"
        total = f"sum by (model_version) (increase(mlops_inference_requests_total{{{selector}}}[{window}]))"
        errors = (
            f'sum by (model_version) (rate(mlops_inference_requests_total{{{selector},status=~"5.."}}[{window}]))'
            f" / {rate}"
        )

        def quantile(q: float) -> str:
            return (
                f"1000 * histogram_quantile({q}, sum by (model_version, le) "
                f"(rate(mlops_inference_request_duration_seconds_bucket{{{selector}}}[{window}])))"
            )

        rates, totals = self.query(rate), self.query(total)
        error_rates = self.query(f"({errors}) or ({rate} * 0)")
        p50, p95 = self.query(quantile(0.5)), self.query(quantile(0.95))
        return [
            VersionStats(
                model_version=version,
                requests=round(totals.get(version, 0.0), 1),
                requests_per_second=round(rates.get(version, 0.0), 3),
                error_rate=_round(error_rates.get(version)),
                p50_ms=_round(p50.get(version)),
                p95_ms=_round(p95.get(version)),
            )
            for version in versions
        ]


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)
