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
[`k8s/inference`](../k8s/inference) with kustomize, sets the
model in the `mlops-inference` ConfigMap, and waits for the rollout.
`k8s-test` runs `scripts/smoke_test.py` against `http://localhost:8091`.

The manifest defines:

| Resource | Purpose |
| --- | --- |
| Namespace `mlops` | Keeps the inference resources together. |
| ConfigMap `mlops-inference` | `MLOPS_TRACKING_URI`, `MLOPS_MODEL_NAME`, `MLOPS_MODEL_VERSION`. |
| Deployment `mlops-inference` | Two replicas (then the HPA), rolling updates with `maxUnavailable: 0`, a 120 s progress deadline, and the hardened pod settings below. |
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

## Resources, config, secrets, and access (MF-051)

`k8s/inference` is a kustomize package (`kubectl apply -k`):

- The `mlops` namespace enforces the `restricted` Pod Security standard.
- Pods run as a non-root user with a read-only root filesystem (scratch
  space on `emptyDir` volumes), no privilege escalation, all capabilities
  dropped, and CPU and memory requests and limits.
- Settings come from the `mlops-inference` ConfigMap, and credentials from
  the `mlops-inference-secrets` Secret, generated from the gitignored
  `k8s/inference/secrets.env` (copied from `secrets.env.example`).
- The `mlops-inference` service account has no token and no permissions.
  The `mlops-deployer` account can manage Deployments, Services, and
  ConfigMaps in `mlops` only, and cannot read Secrets.
- A NetworkPolicy admits only the service port.

`make k8s-config-test` checks all of this against the live cluster.

## Kubernetes deployment adapter (MF-052)

```bash
mlops deploy iranian-churn-classifier 1 -c examples/mlops.yaml --backend kubernetes
mlops deployments status
```

Or set `MLOPS_DEPLOY_BACKEND=kubernetes` (the control API and releases use
it too). Each deployment becomes a Deployment and NodePort Service named
`mlops-<deployment id>`, reachable on `http://localhost:8100` to `8109`.
The adapter:

- pins the image: registry images run by digest and pods are checked
  against it; local images are loaded into kind (their digest is recorded
  but cannot be compared, because kind's import gives them a new one);
- watches the rollout and reports its exact state: rolled out with ready
  and updated counts, progressing, or failed with the reason
  (`ImagePullBackOff`, `CrashLoopBackOff`, `ProgressDeadlineExceeded`, or a
  wrong image digest).

Deployments remember their runtime, so Docker and Kubernetes deployments
can be listed and stopped side by side. Settings: `MLOPS_KUBE_CONTEXT`,
`MLOPS_KUBE_NAMESPACE`, `MLOPS_KUBE_TRACKING_URI`, `MLOPS_KIND_CLUSTER`,
`MLOPS_KUBE_REPLICAS`.

## Recovery and failed rollouts (MF-053)

`make k8s-recovery-test MODEL=... VERSION=...` creates a two-replica
deployment through the adapter and, with prediction traffic running:

| Scenario | What happens | Result on kind |
| --- | --- | --- |
| pod deleted | Kubernetes replaces it; the Service keeps answering | 37 predictions during recovery, 0 failed |
| unpullable image | adapter reports `ErrImagePull`; old pods keep serving; rollback restores it | 0 failed predictions |
| missing model version | adapter reports `ProgressDeadlineExceeded`; old pods keep serving; rollback restores it | 0 failed predictions |

Predictions succeeded after every recovery.

## Limits

- `host.docker.internal` works with Docker Desktop. On Linux, point
  `MLOPS_TRACKING_URI` in the ConfigMap at an address the pods can reach.
- The adapter calls `kubectl` with your current credentials; in a shared
  cluster, run it with the `mlops-deployer` service account instead.
- Metrics, dashboards, autoscaling, and alerts are in
  [`monitoring.md`](monitoring.md).
