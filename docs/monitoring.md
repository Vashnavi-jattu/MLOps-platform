# Monitoring, autoscaling, and load testing

Everything here runs on the local kind cluster from
[`kubernetes.md`](kubernetes.md) (MF-054 to MF-059).

```bash
make k8s-deploy          # inference Deployment, Service, and HPA
make monitoring-up       # Prometheus, Grafana, Alertmanager, kube-state-metrics, Metrics Server
```

| Tool | Where |
| --- | --- |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3001 (anonymous read-only; admin password in `k8s/monitoring/grafana.env`) |
| Alertmanager | inside the cluster at `alertmanager.monitoring.svc:9093` (`kubectl -n monitoring port-forward svc/alertmanager 9093`) |

## Inference metrics (MF-054)

`GET /metrics` on every inference pod. Labels are bounded: route templates
(unknown paths become `other`), known status codes or their class, and the
single model version the pod serves.

| Metric | Type | Labels |
| --- | --- | --- |
| `mlops_inference_requests_total` | counter | `endpoint`, `method`, `status` |
| `mlops_inference_request_duration_seconds` | histogram | `endpoint` |
| `mlops_inference_errors_total` | counter | `endpoint`, `status` (>= 400 only) |
| `mlops_inference_predictions_total` | counter | `model_version` |
| `mlops_inference_model_info` | gauge (1) | `model_name`, `model_version` |
| `mlops_inference_model_ready` | gauge | none |

Prometheus adds `app` (the Deployment), `pod`, and `namespace`.

## Grafana dashboard (MF-055)

**MLOPs inference** (the home dashboard) is provisioned from
[`k8s/monitoring/dashboards/inference.json`](../k8s/monitoring/dashboards/inference.json):
prediction requests per second, P50/P95/P99 latency, 4xx and 5xx error
rates, desired and available replicas, CPU and memory per pod, the model
versions served, and firing alerts.

## Autoscaling (MF-056)

[`k8s/inference/hpa.yaml`](../k8s/inference/hpa.yaml) scales the
`mlops-inference` Deployment on average CPU (target 60% of the 250m
request) between 2 and 10 replicas, adding up to 2 pods every 15 s and
removing 1 every 30 s after a 60 s stabilization window. Change the limits
with:

```bash
make k8s-hpa HPA_MIN=2 HPA_MAX=10
kubectl --context kind-mlops -n mlops get hpa
```

## Load tests (MF-057)

[`loadtest/inference.js`](../loadtest/inference.js) runs with the pinned
`grafana/k6:2.4.0` image at fixed arrival rates:

| Profile | Load |
| --- | --- |
| `smoke` | 2 rps for 30 s |
| `light` | 10 rps for 2 min |
| `medium` | 40 rps for 2 min |
| `heavy` | 100 rps for 2 min |
| `peak` | 80 rps for 2 min (the ramp's plateau) |
| `ramp` | 5 to 80 rps over 3 min, hold 2 min, down to 5 rps, then 3 min at 5 rps |

```bash
make load-test PROFILE=light                       # http://localhost:8091
make load-test PROFILE=medium TARGET=http://host.docker.internal:8100
```

Each run prints requests, throughput, error rate, and P50/P95/P99 and saves
the full k6 summary in `loadtest/results/` (gitignored). A run fails if
more than 1% of requests fail or P95 exceeds 500 ms.

First recorded runs on kind (2 replicas, Apple silicon laptop):

| Profile | Requests | Throughput | Errors | P50 | P95 | P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| light | 1,201 | 10.0 rps | 0% | 19.1 ms | 23.3 ms | 33.3 ms |
| medium | 4,801 | 40.0 rps | 0% | 18.2 ms | 22.2 ms | 29.7 ms |

## Autoscaling report (MF-058)

`make autoscale-report` runs the `ramp` profile inside the cluster and
records request rate, P95 latency, errors, CPU, and replicas every 10 s. The
latest run is in [`reports/autoscaling.md`](reports/autoscaling.md): at 80
rps with 10 replicas, P95 stayed between 25 and 68 ms (one window at 192
ms), with no failed requests; P95 reached 400-712 ms only while pods were
still being added. The first run's high latency came mostly from sending
load through Docker Desktop's port forwarding, so use
`make load-test-cluster PROFILE=...` for capacity numbers and
`make load-test` (from the host) only for end-to-end checks.

## Alerts (MF-059)

Rules live in [`k8s/monitoring/config/alerts.yml`](../k8s/monitoring/config/alerts.yml):

| Alert | Condition | For |
| --- | --- | --- |
| `InferenceHighErrorRate` | more than 5% of `/predict` requests return 5xx | 30 s |
| `InferenceHighLatencyP95` | P95 `/predict` latency above 500 ms | 30 s |
| `InferencePodsUnavailable` | a Deployment in `mlops` has unavailable replicas | 1 min |

Alertmanager receives them; add a receiver (email, Slack, webhook) in
[`config/alertmanager.yml`](../k8s/monitoring/config/alertmanager.yml) to
notify people.

`make alert-test` proves each one fires under a controlled fault, using
isolated scenario Deployments that the Service never routes to:

| Scenario | Fault | Result on kind |
| --- | --- | --- |
| errors | `MLOPS_FAULT_ERROR_RATE=0.5` | `InferenceHighErrorRate` firing after 40 s |
| latency | `MLOPS_FAULT_DELAY_SECONDS=0.8` | `InferenceHighLatencyP95` firing after 40 s |
| unavailable | model version `999999` | `InferencePodsUnavailable` firing after 60 s |

All three reached Alertmanager, and the healthy `mlops-inference`
Deployment fired nothing. The fault-injection variables exist only for
these tests and are off unless set.
