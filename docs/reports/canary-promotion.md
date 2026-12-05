# Progressive canary run (MF-062, MF-065)

Recorded 2026-12-05 09:56 UTC on the local kind cluster with `python scripts/canary_rollout_check.py`.

- Canary run `3cfd69212ca0`: champion deployment `0771edf8a070` (v1), challenger `355c3fbd78ab` (v2).
- Policy: stages 10/25/50/100%, 30 s per stage, at most 2% 5xx, P95 at most 500 ms, at least 10 challenger requests.
- Outcome: **promoted** (expected promoted: PASS).
- Background traffic: {200: 1282} by HTTP status; responses by model version {'1': 624, '2': 658}.

## Stages

| Stage | Result | Gates |
| ---: | --- | --- |
| 10% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 24 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 25 ms (maximum 500 ms) |
| 25% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 55 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 50 ms (maximum 500 ms) |
| 50% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 115 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 48 ms (maximum 500 ms) |
| 100% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 239 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 25 ms (maximum 500 ms) |
