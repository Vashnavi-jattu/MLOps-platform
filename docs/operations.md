# Operations guide

How to run, secure, back up, upgrade, and watch MLOPs. Setup for each
environment is in its own guide; this page links them and covers the work
that comes after.

## Environments

| Environment | Use it for | Setup |
| --- | --- | --- |
| Laptop, Docker Compose | Training, tracking, the API, and the dashboard | [Quick start](../README.md#quick-start), [experiment tracking](experiment-tracking.md) |
| Laptop, kind | Kubernetes serving, autoscaling, canaries, monitoring | [Kubernetes](kubernetes.md), [monitoring](monitoring.md) |
| Azure (AKS) | The hosted demo | [Azure architecture](azure-architecture.md), [Azure deployment](azure-deployment.md) |

### Services and ports on a laptop

| Service | Address | Started by |
| --- | --- | --- |
| MLflow | http://localhost:5001 | `make services-up` |
| Control API | http://127.0.0.1:8000 (`/docs` for OpenAPI) | `mlops api` |
| Dashboard | http://localhost:3000 | `cd web && npm run dev` |
| Inference on kind | http://localhost:8091 | `make k8s-deploy` |
| Canary gateway | http://localhost:8092 | `make canary-test` |
| Prometheus | http://localhost:9090 | `make monitoring-up` |
| Grafana | http://localhost:3001 | `make monitoring-up` |

Everything binds to `127.0.0.1`. Stop the tracking stack with `make
services-down` (data stays in Docker volumes) and the cluster with `make
kind-down`.

## Configuration

The API, inference service, and CLI read environment variables. The main
ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `MLOPS_TRACKING_URI` | `http://localhost:5001` | MLflow server |
| `MLOPS_DATABASE_URL` | SQLite in `~/.mlops` | Platform database, e.g. `postgresql+psycopg://user@host/platform` |
| `MLOPS_DATABASE_PASSWORD_FILE` | none | File holding the database password (Key Vault mount on AKS) |
| `MLOPS_PROJECTS_DIR` | `~/.mlops/projects` | Where projects created through the API are written |
| `MLOPS_ALLOWED_ROOTS` | projects folder and working directory | Folders project configs and datasets must live in, separated by `:` |
| `MLOPS_CORS_ORIGINS` | `http://localhost:3000` | Dashboard origins, comma separated |
| `MLOPS_PUBLIC_READ` | `false` | Let anyone read without a token |
| `MLOPS_AUTH` | `enabled` | `disabled` makes every caller an admin; local use only |
| `MLOPS_DEPLOY_BACKEND` | `docker` | `docker` or `kubernetes` |

The full list for each component is in [Kubernetes](kubernetes.md),
[releases and drift](releases-and-drift.md), and
[Azure deployment](azure-deployment.md).

## Access

Create one token per person or system, with the smallest role that works.
Tokens expire after 90 days unless you pass `--expires-days`.

```bash
mlops auth create-token dashboard --role viewer
mlops auth create-token ci --role operator --expires-days 30
mlops auth list-tokens
mlops auth revoke-token ci
```

To rotate a token, create the new one, switch the client over, then revoke
the old one. Admins can read the audit log at `GET /api/v1/audit`; every
write and every denied request is there. See [security](security.md).

## Releasing a model

1. Train, register, and promote a version (`mlops train`, `mlops models
   register`, `mlops models promote`). Promotion runs the quality gates.
2. Request a release through the API or the dashboard. A second admin
   approves it; nobody can approve their own request.
3. Deploy it as the challenger and run a progressive canary with `mlops
   canary rollout`, which moves traffic 10, 25, 50, then 100 percent and
   rolls back on its own if errors or latency cross the gates.
4. If something goes wrong later, `mlops releases rollback` restores the
   previous healthy release in that slot.

Details: [releases and drift](releases-and-drift.md) and
[CI/CD](ci-cd.md).

## Watching it

- **Dashboards:** the Grafana inference dashboard shows request rate,
  errors, latency percentiles, replicas, CPU and memory, and champion
  versus challenger by version. The web dashboard's Drift page shows drift
  checks.
- **Alerts:** Prometheus alerts on a high error rate, high P95 latency, and
  unavailable inference pods. See [monitoring](monitoring.md) for the rules
  and how they were tested.
- **Drift:** `mlops drift check DEPLOYMENT_ID` compares recent inputs with
  the training reference using PSI. Run it on a schedule (for example a
  CronJob) and review deployments marked `drift`.
- **Health:** `GET /api/v1/health` reports `degraded` when MLflow is down;
  inference pods report readiness only once their model is loaded.

## Backups and restore

| Data | Where | How to back it up |
| --- | --- | --- |
| Platform records (projects, releases, tokens, audit log) | SQLite file or PostgreSQL `platform` | Copy the SQLite file while the API is stopped, or `pg_dump --format=custom` |
| MLflow runs and registry | PostgreSQL `mlflow` | `pg_dump --format=custom` |
| Model artifacts | SeaweedFS volume or Blob Storage | Docker volume backup locally; Blob versioning and soft delete on Azure |

`make db-test` includes a dump and restore of the platform database, so the
procedure is tested. On Azure, PostgreSQL keeps 7 days of automatic
backups with point-in-time restore.

To restore PostgreSQL:

```bash
pg_restore --clean --if-exists --no-owner --dbname "$DATABASE_URL" platform.dump
```

## Upgrades

- **Database schema:** migrations run automatically when the API or CLI
  opens the database, so upgrading means deploying the new version. Take a
  backup first. Databases from before migrations existed are upgraded in
  place.
- **Images:** images are pinned by digest. Build and push new ones through
  CI, then update the digest in the release or manifest.
- **Dependencies:** bump `docker/requirements.lock` and the base image
  digests together, then run `make image-scan`.

## Cost control on Azure

Stop the cluster and database when not demoing:

```bash
make azure-stop
make azure-start
```

The Terraform budget alerts at 50, 80, and 100 percent of the monthly
amount. Costs are in [Azure architecture](azure-architecture.md).

## Regular checks

| How often | What |
| --- | --- |
| Every change | CI: tests, lint, types, image and config scans |
| Weekly | The scheduled security workflow; review `mlops auth list-tokens` |
| Monthly | Restore a backup into a scratch database; review the audit log |
| Each release | Canary rollout with health gates; check the Drift page afterwards |

Problems and fixes are in [troubleshooting](troubleshooting.md).
