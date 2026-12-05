# Canary traffic split (MF-061)

Recorded 2026-12-05 09:51 UTC on the local kind cluster with `python scripts/canary_split_check.py`.

1000 sequential predictions through the gateway (http://127.0.0.1:8092) in 20.2 s; 0 failed.

| Role | Deployment | Model version | Configured | Responses | Observed |
| --- | --- | --- | ---: | ---: | ---: |
| champion | 0771edf8a070 | v1 | 90% | 900 | 90.0% |
| challenger | 355c3fbd78ab | v2 | 10% | 100 | 10.0% |

Result: PASS (challenger share 10.0%, allowed 10 ± 3 points).

nginx's smooth weighted round-robin sends exactly 1 in every 10 requests to the challenger when a single gateway pod handles the traffic, so the observed share matches the configured weight.
