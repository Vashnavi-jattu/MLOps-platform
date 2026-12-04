# Local Kubernetes

MLOPs runs the inference service on a local [kind](https://kind.sigs.k8s.io)
cluster, so Kubernetes work needs no cloud account (MF-048 to MF-050).

## Requirements

- Docker Desktop (pods reach the Compose MLflow at `host.docker.internal`)
- `kind` (`brew install kind`) and `kubectl` (included with Docker Desktop)
- The tracking stack and a registered model: `make services-up`, then train
  and register as described in [`cli.md`](cli.md)

## Cluster and sample app (MF-048)

```bash
make kind-up        # creates the "mlops" cluster from k8s/kind-config.yaml
make kind-sample    # deploys nginx and checks http://localhost:8090
make kind-down      # deletes the cluster
```

The cluster publishes two NodePorts on `127.0.0.1` only: `8090` for the
sample and `8091` for inference.

## Inference Deployment and Service (MF-049)

```bash
make k8s-deploy MODEL=iranian-churn-classifier VERSION=1
make k8s-test MODEL=iranian-churn-classifier VERSION=1
```

`k8s-deploy` builds `mlops-serving:0.1.0`, loads it into kind, applies
[`k8s/inference/inference.yaml`](../k8s/inference/inference.yaml), sets the
model in the `mlops-inference` ConfigMap, and waits for the rollout.
`k8s-test` runs `scripts/smoke_test.py` against `http://localhost:8091`.

The manifest defines:

| Resource | Purpose |
| --- | --- |
| Namespace `mlops` | Keeps the inference resources together. |
| ConfigMap `mlops-inference` | `MLOPS_TRACKING_URI`, `MLOPS_MODEL_NAME`, `MLOPS_MODEL_VERSION`. |
| Deployment `mlops-inference` | Two replicas, rolling updates with `maxUnavailable: 0`, non-root user, dropped capabilities, CPU and memory requests and limits. |
| Service `mlops-inference` | NodePort 30081 (published on `localhost:8091`), routing only to Ready pods. |

## Health probes (MF-050)

| Probe | Endpoint | Settings | Effect |
| --- | --- | --- | --- |
| startup | `GET /health` | every 2 s, up to 30 failures (60 s) | Liveness and readiness wait until the process answers; a process that never starts is restarted. |
| readiness | `GET /ready` | every 5 s, 2 failures | A pod whose model is not loaded receives no traffic. |
| liveness | `GET /health` | every 10 s, 3 failures | A process that stops answering is restarted. |

`make k8s-probe-test` runs `scripts/k8s_probe_check.py`, which checks each
behaviour with a controlled failure in an isolated one-pod copy of the
Deployment that the Service never routes to:

| Scenario | Failure injected | Expected and verified |
| --- | --- | --- |
| healthy | none | All pods Ready; the Service has a ready endpoint for each. |
| readiness | model version `999999` | Pod running, never Ready, 0 restarts. |
| liveness | liveness path answers 404 | Container restarted. |
| startup | container runs `sleep` and never listens | Startup probe fails, container restarted, never Ready. |

All four passed on the local kind cluster (Kubernetes v1.37) when MF-050
was implemented.

## Limits

- `host.docker.internal` works with Docker Desktop. On Linux, point
  `MLOPS_TRACKING_URI` in the ConfigMap at an address the pods can reach.
- These manifests are applied with `kubectl`. A Kubernetes deployment
  adapter for `mlops deploy`, resource configuration, and secrets come in
  MF-051 and MF-052.
