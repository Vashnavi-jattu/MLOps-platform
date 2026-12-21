# Troubleshooting

Find the symptom, then try the fix. CLI errors include an operation ID that
also appears in the JSON logs on stderr, and API errors include a
`request_id`; search the logs for either.

## Exit codes and HTTP status

| CLI exit | HTTP | Meaning | First thing to check |
| --- | --- | --- | --- |
| 2 | 422 | Invalid input or configuration | The message names the field |
| 3 | 503 | A dependency is down (MLflow, the database, a deployment) | `make services-check`, `GET /api/v1/health` |
| 4 | 403 or 409 | A rule refused the action (role, quality gate, lifecycle) | The message says which rule |
| 5 | 404 | Not found | The ID or name, and the project config used |
| 1 | 500 | Unexpected error | The logs for the operation or request ID |

## Tracking and training

**`Cannot reach the MLflow tracking server` (exit 3).** Start the stack
with `make services-up` and check it with `make services-check`. MLflow
listens on port 5001, not 5000, because macOS uses 5000 for AirPlay. Point
somewhere else with `--tracking-uri` or `MLOPS_TRACKING_URI`.

**`Dataset validation failed` (exit 2).** The CSV does not match the
schema in [dataset](dataset.md). Run `mlops data validate CONFIG` for the
full list, or `make data` to download a fresh copy.

**Promotion refused by quality gates (exit 4).** The output lists each
gate with the measured value and the limit. Train a better model or change
the gates in `mlops.yaml` on purpose; see [CLI guide](cli.md#quality-gates).

**A run is missing after restarting Docker.** Check that the volumes still
exist with `docker volume ls`. `make services-verify` logs a run, restarts
the stack, and checks it again.

## Serving and deployments

**`mlops deploy` says the image is missing.** Build it with `make
serving-build`. For kind, `make k8s-deploy` also loads it into the cluster.

**A deployment never becomes ready.** The inference service reports ready
only once the model has loaded. `mlops deployments status ID` shows the
reason; on Kubernetes, `kubectl -n mlops logs deploy/mlops-inference`
usually shows that MLflow was unreachable from the pod (it uses
`host.docker.internal:5001`) or that the version does not exist.

**`422` from `/predict`.** Each instance must have exactly the model's
input columns with the right types. The `details` list names each bad field.
Column names are the dataset's headers with repeated spaces collapsed, so
the CSV's `Call  Failure` is `Call Failure`; copy them from
[`examples/predict.json`](../examples/predict.json).

**`413 payload_too_large`.** Requests are limited to 1000 instances and
2 MiB on the inference service and 1 MiB on the control API. Split the
batch.

## Control API and dashboard

**`401 unauthenticated`.** Send `Authorization: Bearer <token>`. The token
may be expired or revoked: check `mlops auth list-tokens` and create a new
one.

**`403 forbidden`.** The token's role is too low. Viewers read, operators
change things, and admins approve releases and read the audit log. A
release cannot be approved by the person who requested it.

**`must be inside one of the allowed folders`.** Project configs and
datasets must sit under `MLOPS_ALLOWED_ROOTS`. Move the files there or add
the folder to the variable.

**`/health` says `degraded`.** The API is up but MLflow is not; model and
run pages return 503 until it is back.

**The dashboard shows a CORS or network error.** Check that the API is
running and that `MLOPS_CORS_ORIGINS` includes the dashboard's origin. Set
`NEXT_PUBLIC_API_URL` if the API is not at `http://localhost:8000/api/v1`.

**`database is locked` with SQLite.** SQLite allows one writer. Run a
single API process, or use PostgreSQL with `MLOPS_DATABASE_URL`.

**`The platform database (...) is unavailable`.** PostgreSQL cannot be
reached. The message shows the host and port without the password. Check
the server, the firewall or private endpoint, and the password file.

## Kubernetes and monitoring

**Grafana panels are empty.** Open Prometheus at
http://localhost:9090/targets and check that the inference and cAdvisor
targets are up. Send some traffic; most panels show rates.

**The autoscaler shows `<unknown>` targets.** The Metrics Server is not
ready yet. Wait a minute after `make monitoring-up`, then check `kubectl
-n kube-system get deploy metrics-server`.

**A canary rollout rolled back.** That is the health gate working. The
rollout output and `mlops canary history` show which gate failed and at
which step.

## Scans and CI

**Trivy says the cache is locked.** Two scans shared a cache at once. Use
`make image-scan`, which downloads the database once and scans in
parallel safely.

**A new HIGH or CRITICAL vulnerability fails a scan.** Update the base
image digest or the pinned package. If no fix exists, add it to
`.trivyignore.yaml` with a reason, and note it in [security](security.md).

**`make docs` changes files in CI.** A CLI command or API route changed
without regenerating the reference. Run `make docs` and commit the result.

**Pre-commit cannot find Ruff or mypy.** Activate the virtual environment
first, or run `make install` again.
