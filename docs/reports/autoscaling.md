# Autoscaling under load (MF-058)

Recorded 2026-12-05 06:31 UTC on the local kind cluster with `python scripts/autoscale_report.py`. Raw samples: [`autoscaling.csv`](autoscaling.csv).

## Setup

- HPA: 2 to 6 replicas, target 60% average CPU of the 100m request.
- Load: k6 `ramp` profile (5 -> 80 rps over 3 min, hold 2 min, back to 5 rps over 1 min, 3 min at 5 rps), one instance per request.
- Samples every 10 s from Prometheus (30 s rate windows) and the HPA.

## Summary

- k6: `profile=ramp requests=20682 rps=38.3 failed=0.04% p50=18.9ms p95=163.6ms p99=574.9ms`
- First scale-up decision: 41 s after the load started (CPU 83%).
- Peak: 6 desired replicas at 71 s; at most 6 ready at once.
- Load ended at 550 s; the last sample at 550 s had 2 desired and 2 ready replicas.
- P95 latency across samples: 24.3 to 732.7 ms.
- Error rate across samples: at most 0.00%.

## Observations

- **Scale-up worked as configured.** CPU passed the 60% target about 40 s
  into the ramp (16 rps), the HPA added replicas in steps of up to 2, and it
  reached the 6-replica maximum about 70 s in (29 rps). No 5xx responses
  were recorded by the service during the run.
- **6 replicas were not enough for 80 rps with headroom.** Average CPU stayed
  at 200-360% of the request for the whole 80 rps hold, so the HPA wanted more
  replicas than its maximum. P95 latency was usually 24-120 ms but spiked to
  between 200 and 730 ms in several 10-second windows, above the 500 ms
  target in three of them. k6 counted 0.04% failed requests (client-side
  timeouts or connection errors; the service itself returned no errors).
- **Scale-down worked as configured.** About 50 s after traffic fell to
  5 rps, the HPA removed one replica every 30 s and was back at 2 replicas at
  520 s, before the load test ended.
- **Next steps** suggested by this run: raise `maxReplicas` (for example to
  10), or give each pod more CPU or several Uvicorn workers, and run the
  `ramp` profile again to confirm P95 stays under 500 ms.

## Timeline

| t (s) | rps | P95 (ms) | errors (%) | CPU cores | CPU util (%) | desired | ready |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.0 | — | — | 0.01 | 4 | 2 | 2 |
| 10 | 1.6 | 48.33 | 0.0 | 0.03 | 6 | 2 | 2 |
| 20 | 5.48 | 41.4 | 0.0 | 0.04 | 6 | 2 | 2 |
| 30 | 10.76 | 31.69 | 0.0 | 0.23 | 16 | 2 | 2 |
| 41 | 16.2 | 39.23 | 0.0 | 0.24 | 83 | 3 | 2 |
| 51 | 20.44 | 42.82 | 0.0 | 0.45 | 83 | 3 | 3 |
| 61 | 24.6 | 42.95 | 0.0 | 0.73 | 143 | 5 | 5 |
| 71 | 28.76 | 61.48 | 0.0 | 0.36 | 235 | 6 | 5 |
| 82 | 33.0 | 58.79 | 0.0 | 1.06 | 235 | 6 | 6 |
| 92 | 37.08 | 44.87 | 0.0 | 0.46 | 190 | 6 | 6 |
| 102 | 41.33 | 24.78 | 0.0 | 0.64 | 167 | 6 | 6 |
| 112 | 42.92 | 237.81 | 0.0 | 0.76 | 167 | 6 | 6 |
| 122 | 48.42 | 628.15 | 0.0 | 0.61 | 119 | 6 | 6 |
| 133 | 51.72 | 732.7 | 0.0 | 1.86 | 181 | 6 | 6 |
| 143 | 58.73 | 451.06 | 0.0 | 0.83 | 311 | 6 | 6 |
| 153 | 62.24 | 119.84 | 0.0 | 0.98 | 311 | 6 | 6 |
| 163 | 66.88 | 43.9 | 0.0 | 1.24 | 255 | 6 | 6 |
| 174 | 70.6 | 102.25 | 0.0 | 1.47 | 209 | 6 | 6 |
| 184 | 74.68 | 120.93 | 0.0 | 0.42 | 209 | 6 | 6 |
| 194 | 78.52 | 43.59 | 0.0 | 1.44 | 267 | 6 | 6 |
| 204 | 80.88 | 208.9 | 0.0 | 1.39 | 245 | 6 | 6 |
| 214 | 79.88 | 460.51 | 0.0 | 1.26 | 245 | 6 | 6 |
| 224 | 79.28 | 582.86 | 0.0 | 1.15 | 246 | 6 | 6 |
| 234 | 80.24 | 406.15 | 0.0 | 1.64 | 363 | 6 | 6 |
| 245 | 80.0 | 362.78 | 0.0 | 0.39 | 363 | 6 | 6 |
| 255 | 79.88 | 238.89 | 0.0 | 1.69 | 328 | 6 | 6 |
| 265 | 79.92 | 24.5 | 0.0 | 1.23 | 283 | 6 | 6 |
| 275 | 80.04 | 24.47 | 0.0 | 1.07 | 283 | 6 | 6 |
| 286 | 80.12 | 24.54 | 0.0 | 1.38 | 232 | 6 | 6 |
| 296 | 80.04 | 198.15 | 0.0 | 1.35 | 229 | 6 | 6 |
| 306 | 79.43 | 200.93 | 0.0 | 1.62 | 229 | 6 | 6 |
| 316 | 76.31 | 24.91 | 0.0 | 0.67 | 233 | 6 | 6 |
| 326 | 65.75 | 24.44 | 0.0 | 0.98 | 274 | 6 | 6 |
| 336 | 53.0 | 24.39 | 0.0 | 0.83 | 274 | 6 | 6 |
| 346 | 40.8 | 24.42 | 0.0 | 0.72 | 199 | 6 | 6 |
| 357 | 28.16 | 24.31 | 0.0 | 0.5 | 143 | 6 | 6 |
| 367 | 15.8 | 24.32 | 0.0 | 0.2 | 143 | 6 | 6 |
| 377 | 8.0 | 24.62 | 0.0 | 0.13 | 88 | 6 | 6 |
| 387 | 4.96 | 24.85 | 0.0 | 0.11 | 37 | 6 | 6 |
| 397 | 4.92 | 24.49 | 0.0 | 0.06 | 37 | 6 | 6 |
| 408 | 4.84 | 24.99 | 0.0 | 0.09 | 25 | 6 | 6 |
| 418 | 5.0 | 34.38 | 0.0 | 0.09 | 21 | 6 | 6 |
| 428 | 4.52 | 35.87 | 0.0 | 0.06 | 21 | 5 | 5 |
| 438 | 4.5 | 24.78 | 0.0 | 0.03 | 21 | 5 | 5 |
| 449 | 4.64 | 33.89 | 0.0 | 0.07 | 19 | 5 | 5 |
| 459 | 4.84 | 36.25 | 0.0 | 0.09 | 20 | 4 | 4 |
| 469 | 5.29 | 35.46 | 0.0 | 0.07 | 20 | 4 | 4 |
| 479 | 5.01 | 34.34 | 0.0 | 0.04 | 24 | 4 | 4 |
| 489 | 5.08 | 36.77 | 0.0 | 0.13 | 23 | 3 | 3 |
| 500 | 4.95 | 34.88 | 0.0 | 0.08 | 23 | 3 | 3 |
| 510 | 5.28 | 39.47 | 0.0 | — | 32 | 3 | 3 |
| 520 | 4.95 | 36.31 | 0.0 | 0.08 | 31 | 2 | 2 |
| 530 | 4.85 | 24.95 | 0.0 | — | 31 | 2 | 2 |
| 540 | 4.72 | 24.75 | 0.0 | 0.09 | 41 | 2 | 2 |
| 550 | 3.08 | 24.63 | 0.0 | 0.09 | 51 | 2 | 2 |
