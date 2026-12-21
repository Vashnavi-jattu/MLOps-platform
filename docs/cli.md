# MLOPs CLI guide

This guide covers the workflow, exit codes, and quality gates. Every
command and option is listed in the generated [CLI reference](reference/cli.md).
Every command has `--help` with examples, for example `mlops train --help`.
Results go to **stdout**. Structured JSON logs and error messages go to
**stderr**, so `--output json` output can be piped straight into tools like
`jq`.

Commands that talk to MLflow read the tracking server from
`tracking.tracking_uri` in `mlops.yaml`. You can override it with
`--tracking-uri` or the `MLOPS_TRACKING_URI` environment variable. Before
doing any work, they check that an HTTP tracking server responds.

## Typical workflow

```bash
mlops init churn-project                       # 1. scaffold a project
cp examples/data/iranian_churn.csv churn-project/data/
mlops data validate churn-project/mlops.yaml   # 2. check the data
make services-up                               # 3. start MLflow (repo root)
mlops train -c churn-project/mlops.yaml        # 4. train and log runs
mlops runs list -c churn-project/mlops.yaml    # 5. compare runs
mlops models register RUN_ID -c churn-project/mlops.yaml
mlops models promote churn-project-classifier 1 -c churn-project/mlops.yaml
```

## Commands

| Command | What it does |
| --- | --- |
| `mlops init [PATH] [--name] [--dataset] [--force]` | Writes `mlops.yaml`, `train.py`, and `requirements.txt` into `PATH` (default `.`) and validates the config. Refuses to overwrite existing files without `--force`. |
| `mlops config validate [CONFIG]` | Validates `mlops.yaml` (default `./mlops.yaml`). |
| `mlops data validate [CONFIG]` | Validates the configured CSV's columns, types, ranges, and target. |
| `mlops train [-c CONFIG] [--seed N] [--tracking-uri URI] [-o json]` | Validates config and data, trains every model in `training.models`, logs one MLflow run per model, and prints run IDs and test metrics. |
| `mlops runs list [-c CONFIG] [--limit N] [--sort METRIC] [-o json]` | Lists the experiment's runs, best `--sort` metric first (default `test_roc_auc`). |
| `mlops runs show RUN_ID [-c CONFIG] [-o json]` | Shows a run's parameters, metrics, lineage tags (Git SHA, dataset SHA256, seed), and artifacts. |
| `mlops models list [-c CONFIG] [-o json]` | Lists registered models with their latest version and aliases. |
| `mlops models show NAME [VERSION \| --alias ALIAS] [-c CONFIG] [-o json]` | Shows one version, the version behind an alias, or every version, with source run, dataset SHA256, Git SHA, and metrics. |
| `mlops models register RUN_ID [--name NAME] [-c CONFIG] [-o json]` | Registers a finished run's model as a new version (name defaults to `registry.model_name`). |
| `mlops serve NAME (--version V \| --alias A) [--port 8080]` | Runs the inference API in the foreground for one pinned version. |
| `mlops deploy NAME VERSION [-c CONFIG] [--port P] [--no-wait] [-o json]` | Starts an inference container (`mlops-serving:1.0.0`, built with `make serving-build`) on the Compose network and waits until `/ready` is healthy. |
| `mlops deployments status [ID] [-o json]` | Lists deployments with status refreshed from Docker and `/ready` (`starting`, `healthy`, `failed`, `stopped`). |
| `mlops deployments stop ID [-o json]` | Removes the deployment's container. |
| `mlops predict ID (--input JSON \| --input-file PATH) [-o json]` | Sends `{"instances": [...]}` (or a bare list) to a healthy deployment and prints labels and probabilities; field errors from the service are listed. |
| `mlops api [--port 8000]` | Runs the control REST API (`/api/v1`, docs at `/docs`). Requests need a bearer token unless `MLOPS_PUBLIC_READ=true` (reads only) or `MLOPS_AUTH=disabled` (local throwaway setups). |
| `mlops auth create-token NAME --role viewer\|operator\|admin` | Creates an API token, printed once; only its SHA-256 hash is stored. |
| `mlops auth list-tokens [-o json]` | Lists token names, roles, and revocation times. |
| `mlops auth revoke-token NAME` | Revokes a token immediately. |
| `mlops models promote NAME VERSION [-c CONFIG] [-o json]` | Marks the version `challenger`, evaluates the `quality_gates` from the config, and moves `champion` to it only if every gate passes. Each check is printed with its reason. |

`python train.py` in a project made by `mlops init` is equivalent to
`mlops train`.

Deployment records live in `$MLOPS_HOME/platform.db` (default `~/.mlops`).
The Docker adapter reads `MLOPS_SERVING_IMAGE`, `MLOPS_DOCKER_NETWORK`, and
`MLOPS_DEPLOY_TRACKING_URI` (the tracking URI as seen from inside the
container, default `http://mlflow:5000`).

## API roles

| Role | Can |
| --- | --- |
| viewer | Read projects, runs, models, deployments, releases, and operations. |
| operator | Also create projects, train, register, promote, deploy, stop, predict, and request or deploy releases. |
| admin | Also approve or reject other people's releases and read `GET /api/v1/audit`. |

Every write and every denied request is recorded in the audit log with the
actor, role, method, path, status code, and outcome.

## Exit codes

| Code | Meaning | Examples |
| --- | --- | --- |
| `0` | Success. | |
| `1` | Unexpected error. The message shows only an operation ID; logs record the exception type but not its text, which might contain secrets. | A bug or an unhandled library failure. |
| `2` | Invalid input that you can fix. | Unknown option or command, bad `mlops.yaml`, dataset schema violations, `init` without `--force` over existing files. |
| `3` | A required service is unavailable. | MLflow tracking server not running or wrong `tracking_uri`. |
| `4` | A lifecycle rule refused the request. | Registering a failed run, or promoting a version that fails a quality gate. |
| `5` | Not found. | Unknown run ID, model, version, or alias. |

Error messages include a stable error code in brackets, for example
`[quality_gate_failed]`, and the operation ID that links them to the logs.

## Quality gates

Promotion uses the `quality_gates` section of `mlops.yaml`:

```yaml
quality_gates:
  min_metrics:          # each metric must be at least this value
    test_roc_auc: 0.75
    test_f1: 0.5
  max_regression:       # each may drop at most this much vs. the baseline
    test_roc_auc: 0.01
    test_f1: 0.02
  require_schema_match: true   # model inputs must equal the dataset features
  baseline_alias: champion
```

Allowed metric names are `test_` or `validation_` followed by `precision`,
`recall`, `f1`, or `roc_auc`. A missing metric fails its gate. The gate
result and every check are saved on the model version as the tags
`mlops.quality_gate` and `mlops.quality_gate_checks`, and every alias change
is kept in the registered model's `mlops.alias_history` tag (latest 25).

## Training in Docker

```bash
make services-up
make docker-train        # build the pinned image and train examples/mlops.yaml
make docker-train-test   # end-to-end check (MF-029)
```

The image is defined in `docker/training/Dockerfile`. It uses a
digest-pinned Python 3.13 base image and the pinned
`docker/requirements.lock`. Regenerate the lock with `make
docker-train-lock` after changing dependencies. To train a different
project, set `MLOPS_PROJECT_DIR` to a folder that contains `mlops.yaml` and
its data. The folder is mounted read-only at `/project`.

Training is reproducible within one image: two container runs give identical
metrics. Results can differ slightly between the container and a host
Python environment, because floating-point behaviour depends on the platform
and its libraries. Compare runs from the same environment.
