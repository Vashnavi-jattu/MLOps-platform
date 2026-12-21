# Progressive canary run (MF-062, MF-065)

Recorded 2026-12-21 22:45 UTC on the local kind cluster with `python scripts/canary_rollout_check.py` `--fault-error-rate 0.3`.

- Canary run `49904a03a31e`: champion deployment `7d6071b12342` (v10), challenger `998d1cd1e144` (v9).
- Policy: stages 10/25/50/100%, 30 s per stage, at most 2% 5xx, P95 at most 500 ms, at least 10 challenger requests.
- Outcome: **rolled_back** (expected rolled_back: PASS).
- Failure reason: Stage 10%: error_rate (30.00% 5xx (maximum 2.00%))
- Recovery: 11.31 s from detection until 20 consecutive gateway predictions came from the champion.
- Background traffic: {200: 404, 500: 12} by HTTP status; responses by model version {'10': 383, '9': 21}.

## Stages

| Stage | Result | Gates |
| ---: | --- | --- |
| 10% | fail | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 24 requests (minimum 10); ✗ error_rate: 30.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 25 ms (maximum 500 ms) |
