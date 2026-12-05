# Progressive canary run (MF-062, MF-065)

Recorded 2026-12-05 09:59 UTC on the local kind cluster with `python scripts/canary_rollout_check.py` `--fault-error-rate 0.3`.

- Canary run `8190fb7beb12`: champion deployment `0771edf8a070` (v1), challenger `355c3fbd78ab` (v2).
- Policy: stages 10/25/50/100%, 30 s per stage, at most 2% 5xx, P95 at most 500 ms, at least 10 challenger requests.
- Outcome: **rolled_back** (expected rolled_back: PASS).
- Failure reason: Stage 10%: error_rate (15.00% 5xx (maximum 2.00%))
- Recovery: 11.33 s from detection until 20 consecutive gateway predictions came from the champion.
- Background traffic: {200: 392, 500: 12} by HTTP status; responses by model version {'1': 358, '2': 34}.

## Stages

| Stage | Result | Gates |
| ---: | --- | --- |
| 10% | fail | ✓ rollout: Rolled out: 2/2 ready, 2 updated.; ✓ traffic: 24 requests (minimum 10); ✗ error_rate: 15.00% 5xx (maximum 2.00%); ✓ p95_latency: P95 47 ms (maximum 500 ms) |
