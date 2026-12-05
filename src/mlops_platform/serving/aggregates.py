"""Privacy-conscious live input aggregates (MF-067).

The inference service never stores or logs request values. For drift
monitoring it only increments counters: for each feature, how many inputs
fell into each bin of the model's training reference (MF-066), and how many
predicted probabilities fell into each probability bin. Counts are kept per
hour, and hours older than the retention period (24 by default,
``MLOPS_MONITORING_RETENTION_HOURS``) are discarded. Process restarts
start from zero; Prometheus keeps the same counters for its own retention.

Values never leave the request: a raw value is reduced to a bin index
immediately, and only those counts are exposed at
``GET /monitoring/aggregates`` and as Prometheus counters.
"""

import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from mlops_platform.drift import PROBABILITY_EDGES, bin_index

HOUR = 3600


@dataclass
class _Bucket:
    start: int
    rows: int = 0
    features: dict[str, list[int]] = field(default_factory=dict)
    unseen: dict[str, int] = field(default_factory=dict)
    predictions: list[int] = field(default_factory=list)


class InputAggregates:
    def __init__(
        self,
        reference: dict[str, Any],
        retention_hours: int | None = None,
        clock: Any = time.time,
    ) -> None:
        self.reference = reference
        self.retention_hours = retention_hours or int(
            os.environ.get("MLOPS_MONITORING_RETENTION_HOURS", "24")
        )
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: deque[_Bucket] = deque()
        self._prediction_edges = PROBABILITY_EDGES[1:-1]

    def bins_for(self, record: dict[str, Any]) -> dict[str, int | None]:
        """Each feature's bin for one input (None for an unseen category)."""
        result: dict[str, int | None] = {}
        for name, spec in self.reference["features"].items():
            if name not in record:
                continue
            if spec["kind"] == "numeric":
                result[name] = bin_index(float(record[name]), spec["edges"])
            else:
                raw = record[name]
                # 1.0 and 1 are the same category code.
                if isinstance(raw, float) and raw.is_integer():
                    raw = int(raw)
                value = str(raw)
                result[name] = (
                    spec["categories"].index(value)
                    if value in spec["categories"]
                    else None
                )
        return result

    def observe(
        self, records: list[dict[str, Any]], probabilities: list[float | None]
    ) -> list[dict[str, int | None]]:
        """Count a batch; return the bins so callers can update metrics."""
        all_bins = [self.bins_for(record) for record in records]
        with self._lock:
            bucket = self._current_bucket()
            bucket.rows += len(records)
            for bins in all_bins:
                for name, index in bins.items():
                    if index is None:
                        bucket.unseen[name] = bucket.unseen.get(name, 0) + 1
                        continue
                    counts = bucket.features.setdefault(
                        name, [0] * len(self.reference["features"][name]["proportions"])
                    )
                    counts[index] += 1
            if not bucket.predictions:
                bucket.predictions = [0] * (len(self._prediction_edges) + 1)
            for probability in probabilities:
                if probability is not None:
                    bucket.predictions[
                        bin_index(probability, self._prediction_edges)
                    ] += 1
        return all_bins

    def prediction_bin(self, probability: float) -> int:
        return bin_index(probability, self._prediction_edges)

    def snapshot(self, window_hours: int = 1) -> dict[str, Any]:
        """Summed counts over the last ``window_hours`` hourly buckets."""
        window_hours = max(1, min(window_hours, self.retention_hours))
        now = int(self._clock())
        cutoff = (now // HOUR - window_hours + 1) * HOUR
        features: dict[str, list[int]] = {
            name: [0] * len(spec["proportions"])
            for name, spec in self.reference["features"].items()
        }
        unseen: dict[str, int] = {}
        predictions = [0] * (len(self._prediction_edges) + 1)
        rows = 0
        with self._lock:
            self._expire(now)
            buckets = [b for b in self._buckets if b.start >= cutoff]
            for bucket in buckets:
                rows += bucket.rows
                for name, counts in bucket.features.items():
                    features[name] = [
                        a + b for a, b in zip(features[name], counts, strict=True)
                    ]
                for name, count in bucket.unseen.items():
                    unseen[name] = unseen.get(name, 0) + count
                if bucket.predictions:
                    predictions = [
                        a + b
                        for a, b in zip(predictions, bucket.predictions, strict=True)
                    ]
        return {
            "window_hours": window_hours,
            "window_start": cutoff,
            "retention_hours": self.retention_hours,
            "rows": rows,
            "features": features,
            "unseen_categories": unseen,
            "predictions": predictions,
            "reference": {
                "dataset": self.reference.get("dataset"),
                "created_at": self.reference.get("created_at"),
                "thresholds": self.reference.get("thresholds"),
            },
        }

    def _current_bucket(self) -> _Bucket:
        now = int(self._clock())
        start = now // HOUR * HOUR
        self._expire(now)
        if not self._buckets or self._buckets[-1].start != start:
            self._buckets.append(_Bucket(start))
        return self._buckets[-1]

    def _expire(self, now: int) -> None:
        oldest = (now // HOUR - self.retention_hours + 1) * HOUR
        while self._buckets and self._buckets[0].start < oldest:
            self._buckets.popleft()
