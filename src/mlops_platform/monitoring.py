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

    def query(self, expression: str, key: str = "model_version") -> dict[str, float]:
        """Run an instant query; map each series' ``key`` label to its value."""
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
            label = series["metric"].get(key, "")
            value = float(series["value"][1])
            if value == value:  # skip NaN (no traffic in the window)
                values[label] = value
        return values

    def compare_versions(
        self, versions: list[str], window: str = "1m", app: str | None = None
    ) -> list[VersionStats]:
        """Request count and rate, 5xx error rate, and P50/P95 per version."""
        selector = 'endpoint="/predict"'
        if app:
            selector += f',app=~"{app}"'
        selector += f',model_version=~"{"|".join(versions)}"'
        return self._stats("model_version", versions, selector, window)

    def compare_apps(self, apps: list[str], window: str = "1m") -> list[VersionStats]:
        """The same statistics per Deployment (``app`` label); used by canary
        gates, where champion and challenger may serve the same version."""
        selector = f'endpoint="/predict",app=~"{"|".join(apps)}"'
        return self._stats("app", apps, selector, window)

    def _stats(
        self, group: str, keys: list[str], selector: str, window: str
    ) -> list[VersionStats]:
        metric = "mlops_inference_requests_total"
        rate = f"sum by ({group}) (rate({metric}{{{selector}}}[{window}]))"
        total = f"sum by ({group}) (increase({metric}{{{selector}}}[{window}]))"
        errors = (
            f'sum by ({group}) (rate({metric}{{{selector},status=~"5.."}}[{window}]))'
            f" / {rate}"
        )

        def quantile(q: float) -> str:
            return (
                f"1000 * histogram_quantile({q}, sum by ({group}, le) "
                f"(rate(mlops_inference_request_duration_seconds_bucket{{{selector}}}[{window}])))"
            )

        rates, totals = self.query(rate, group), self.query(total, group)
        error_rates = self.query(f"({errors}) or ({rate} * 0)", group)
        p50, p95 = self.query(quantile(0.5), group), self.query(quantile(0.95), group)
        return [
            VersionStats(
                model_version=key,
                requests=round(totals.get(key, 0.0), 1),
                requests_per_second=round(rates.get(key, 0.0), 3),
                error_rate=_round(error_rates.get(key)),
                p50_ms=_round(p50.get(key)),
                p95_ms=_round(p95.get(key)),
            )
            for key in keys
        ]


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)
