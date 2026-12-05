# Autoscaling under load (MF-058)

Recorded 2026-12-05 10:43 UTC on the local kind cluster with `python scripts/autoscale_report.py`. Raw samples: [`autoscaling.csv`](autoscaling.csv).

## Setup

- HPA: 2 to 10 replicas, target 60% average CPU of the 250m request.
- Load: k6 `ramp` profile (5 -> 80 rps over 3 min, hold 2 min, back to 5 rps over 1 min, 3 min at 5 rps), one instance per request, run inside the cluster against the Service (`make load-test-cluster`).
- Samples every 10 s from Prometheus (30 s rate windows) and the HPA.

## Summary

- k6: `profile=ramp requests=20684 rps=38.3 failed=0.00% p50=17.3ms p95=90.0ms p99=517.7ms`
- First scale-up decision: 71 s after the load started (CPU 80%).
- Peak: 10 desired replicas at 192 s; at most 10 ready at once.
- Load ended at 546 s; the last sample at 638 s had 2 desired and 2 ready replicas.
- P95 latency across samples: 24.2 to 711.7 ms.
- Error rate across samples: at most 0.00%.

## Observations

- **The earlier P95 problem came mostly from the test path, not the pods.**
  The first run (2026-12-05 06:31 UTC) sent load from the host through
  Docker Desktop's port forwarding into kind. Holding 80 rps on 6 replicas,
  that path measured P95 2,391 ms from the host but 78 ms from inside the
  cluster in back-to-back runs. Load tests now run inside the cluster
  (`make load-test-cluster`).
- **A label bug sent some traffic to other pods.** Deployments created by the
  Kubernetes adapter shared the `app.kubernetes.io/name: mlops-inference`
  label, so the `mlops-inference` Service also routed to them. They now use
  `mlops-model`, and this run had no other deployments.
- **Settings changed:** CPU request 100m -> 250m (so the HPA's percentage
  reflects real load), `maxReplicas` 6 -> 10. Several Uvicorn workers per pod
  were not added: each worker would keep its own Prometheus metrics and drift
  aggregates, and the measurements above showed it was not needed.
- **Result at 80 rps:** with 10 replicas the P95 stayed between 25 and 68 ms
  in every 10-second window but one (192 ms). P95 rose to 400-712 ms only
  while the HPA was still adding pods (150-200 s into the ramp), and no
  request failed. Overall: P50 17 ms, P95 90 ms, P99 518 ms.
- **Scale-down:** from about 400 s the HPA removed pods gradually and was
  back at 2 replicas at 638 s.
- **Possible next step:** a minimum of 3 replicas or a lower CPU target
  would start scaling earlier and shorten the slow period during a fast
  ramp.

## Timeline

| t (s) | rps | P95 (ms) | errors (%) | CPU cores | CPU util (%) | desired | ready |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.0 | — | — | — | 3 | 2 | 2 |
| 10 | 1.36 | 71.67 | 0.0 | 0.01 | 3 | 2 | 2 |
| 20 | 5.12 | 42.92 | 0.0 | 0.08 | 3 | 2 | 2 |
| 30 | 10.36 | 33.9 | 0.0 | 0.06 | 2 | 2 | 2 |
| 41 | 14.6 | 24.65 | 0.0 | 0.26 | 34 | 2 | 2 |
| 51 | 18.72 | 24.5 | 0.0 | — | 34 | 2 | 2 |
| 61 | 22.96 | 24.76 | 0.0 | 0.4 | 52 | 2 | 2 |
| 71 | 28.12 | 24.95 | 0.0 | — | 80 | 3 | 2 |
| 81 | 32.32 | 24.84 | 0.0 | 0.24 | 104 | 4 | 3 |
| 91 | 36.44 | 33.24 | 0.0 | 0.82 | 104 | 4 | 4 |
| 101 | 40.56 | 24.88 | 0.0 | 0.75 | 131 | 4 | 4 |
| 111 | 44.4 | 24.73 | 0.0 | 0.91 | 95 | 5 | 4 |
| 121 | 48.96 | 40.45 | 0.0 | 0.96 | 95 | 5 | 5 |
| 132 | 53.12 | 40.19 | 0.0 | 0.64 | 73 | 5 | 5 |
| 142 | 57.28 | 24.84 | 0.0 | 0.97 | 77 | 7 | 5 |
| 152 | 57.88 | 408.9 | 0.0 | 1.4 | 77 | 7 | 7 |
| 162 | 62.39 | 394.36 | 0.0 | 1.91 | 77 | 7 | 7 |
| 172 | 68.96 | 399.6 | 0.0 | 1.39 | 128 | 9 | 7 |
| 182 | 72.62 | 680.47 | 0.0 | 1.41 | 128 | 9 | 9 |
| 192 | 76.01 | 711.66 | 0.0 | 2.11 | 90 | 10 | 10 |
| 202 | 81.92 | 76.4 | 0.0 | 0.97 | 133 | 10 | 10 |
| 212 | 80.23 | 68.07 | 0.0 | 1.49 | 133 | 10 | 10 |
| 223 | 79.84 | 49.25 | 0.0 | 1.07 | 78 | 10 | 10 |
| 233 | 79.91 | 67.23 | 0.0 | 1.24 | 60 | 10 | 10 |
| 243 | 80.04 | 41.41 | 0.0 | 1.04 | 60 | 10 | 10 |
| 253 | 80.36 | 41.02 | 0.0 | 1.34 | 59 | 10 | 10 |
| 263 | 79.96 | 24.91 | 0.0 | 1.32 | 59 | 10 | 10 |
| 273 | 80.0 | 24.72 | 0.0 | 1.27 | 59 | 10 | 10 |
| 283 | 80.04 | 24.47 | 0.0 | 0.73 | 59 | 10 | 10 |
| 293 | 80.12 | 24.61 | 0.0 | 1.26 | 53 | 10 | 10 |
| 303 | 80.04 | 42.75 | 0.0 | 1.27 | 53 | 10 | 10 |
| 313 | 77.04 | 192.04 | 0.0 | 1.5 | 52 | 10 | 10 |
| 324 | 69.36 | 217.95 | 0.0 | 1.32 | 60 | 10 | 10 |
| 334 | 57.72 | 24.74 | 0.0 | 0.48 | 60 | 10 | 10 |
| 344 | 44.96 | 24.82 | 0.0 | 0.48 | 60 | 10 | 10 |
| 354 | 32.44 | 24.95 | 0.0 | 0.36 | 33 | 10 | 10 |
| 364 | 19.84 | 29.33 | 0.0 | 0.25 | 33 | 10 | 10 |
| 374 | 10.21 | 38.19 | 0.0 | 0.19 | 21 | 10 | 10 |
| 384 | 5.47 | 47.64 | 0.0 | 0.13 | 8 | 10 | 10 |
| 394 | 4.97 | 48.14 | 0.0 | 0.1 | 8 | 10 | 10 |
| 405 | 5.03 | 46.96 | 0.0 | 0.14 | 6 | 9 | 9 |
| 415 | 4.79 | 47.64 | 0.0 | 0.08 | 6 | 9 | 9 |
| 425 | 5.08 | 46.12 | 0.0 | 0.12 | 6 | 9 | 9 |
| 435 | 4.95 | 47.04 | 0.0 | 0.11 | 6 | 8 | 8 |
| 445 | 4.89 | 46.78 | 0.0 | 0.12 | 7 | 8 | 8 |
| 455 | 5.0 | 46.68 | 0.0 | 0.13 | 7 | 8 | 8 |
| 465 | 5.07 | 45.7 | 0.0 | 0.1 | 7 | 7 | 7 |
| 475 | 4.99 | 90.67 | 0.0 | 0.14 | 6 | 7 | 7 |
| 485 | 5.04 | 93.61 | 0.0 | 0.17 | 6 | 7 | 7 |
| 496 | 4.93 | 77.04 | 0.0 | 0.12 | 10 | 6 | 6 |
| 506 | 5.12 | 47.25 | 0.0 | 0.08 | 16 | 6 | 6 |
| 516 | 4.79 | 46.84 | 0.0 | 0.1 | 16 | 6 | 6 |
| 526 | 4.96 | 46.39 | 0.0 | 0.04 | 11 | 6 | 6 |
| 536 | 4.92 | 49.41 | 0.0 | 0.12 | 8 | 5 | 5 |
| 546 | 4.18 | 49.28 | 0.0 | 0.15 | 8 | 5 | 5 |
| 556 | 2.24 | 47.5 | 0.0 | 0.02 | 9 | 5 | 5 |
| 567 | 0.12 | 24.25 | 0.0 | 0.03 | 10 | 5 | 5 |
| 577 | 0.0 | — | — | 0.02 | 2 | 4 | 4 |
| 587 | 0.0 | — | — | 0.02 | 2 | 4 | 4 |
| 598 | 0.0 | — | — | 0.01 | 2 | 4 | 4 |
| 608 | 0.0 | — | — | 0.02 | 2 | 3 | 3 |
| 618 | 0.0 | — | — | 0.01 | 2 | 3 | 3 |
| 628 | 0.0 | — | — | 0.01 | 2 | 3 | 3 |
| 638 | 0.0 | — | — | 0.01 | 1 | 2 | 2 |
