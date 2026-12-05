# Synthetic drift test (MF-068)

Recorded 2026-12-05 10:05 UTC with `python scripts/drift_simulation.py iranian-churn-classifier 3`.

## Method

- Model: iranian-churn-classifier v3, training reference from run `e3686a621a474ae19fe2471acdf23b32` (dataset SHA256 `90d5fb6bd163…`, 1890 training rows).
- Traffic: 600 rows sampled with seed 7 from the held-out test split, sent once unchanged and once shifted (`Seconds of Use` × 3, `Complains` = 1).
- Metric: PSI per feature over reference bins; warning at 0.1, drift at 0.25; at least 100 inputs needed.

Result: **PASS**: reference-like traffic is `stable`; shifted traffic is `drift` with drift flagged on Complains, Seconds of Use.

## Reference-like traffic

| Feature | PSI | Status |
| --- | ---: | --- |
| Customer Value | 0.057 | stable |
| Seconds of Use | 0.056 | stable |
| Frequency of SMS | 0.040 | stable |
| Frequency of use | 0.039 | stable |
| Subscription Length | 0.033 | stable |
| Distinct Called Numbers | 0.024 | stable |
| Call Failure | 0.012 | stable |
| Charge Amount | 0.011 | stable |
| Status | 0.003 | stable |
| Complains | 0.001 | stable |
| Age Group | 0.000 | stable |
| Age | 0.000 | stable |
| Tariff Plan | 0.000 | stable |

## Shifted traffic

| Feature | PSI | Status |
| --- | ---: | --- |
| Complains | 10.671 | drift |
| Seconds of Use | 0.962 | drift |
| Customer Value | 0.057 | stable |
| Frequency of SMS | 0.040 | stable |
| Frequency of use | 0.039 | stable |
| Subscription Length | 0.033 | stable |
| Distinct Called Numbers | 0.024 | stable |
| Call Failure | 0.012 | stable |
| Charge Amount | 0.011 | stable |
| Status | 0.003 | stable |
| Age Group | 0.000 | stable |
| Age | 0.000 | stable |
| Tariff Plan | 0.000 | stable |
