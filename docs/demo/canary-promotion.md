# Progressive canary run (MF-062, MF-065)

Recorded 2026-12-21 22:44 UTC on the local kind cluster with `python scripts/canary_rollout_check.py`.

- Canary run `d6dbdde388d6`: champion deployment `998d1cd1e144` (v9), challenger `7d6071b12342` (v10).
- Policy: stages 10/25/50/100%, 30 s per stage, at most 2% 5xx, P95 at most 500 ms, at least 10 challenger requests.
- Outcome: **promoted** (expected promoted: PASS).
- Background traffic: {0: 1, 200: 1320} by HTTP status; responses by model version {'10': 675, '9': 645}.

## Stages

| Stage | Result | Gates |
| ---: | --- | --- |
| 10% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 24 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 24 ms (maximum 500 ms) |
| 25% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 60 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 24 ms (maximum 500 ms) |
| 50% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 120 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 25 ms (maximum 500 ms) |
| 100% | pass | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 240 requests (minimum 10); ✓ error_rate: 0.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 24 ms (maximum 500 ms) |
