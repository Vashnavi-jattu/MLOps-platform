# CI/CD and releases

## Workflows

| Workflow | File | Runs on | What it does |
| --- | --- | --- | --- |
| Backend CI (MF-043) | `.github/workflows/python-ci.yml` | pushes to `main`, pull requests (not `web/` or Markdown only) | Ruff, mypy, and pytest on Python 3.11 to 3.13, then a Docker job that starts the tracking stack and runs the containerized training, inference image, and full train-to-predict tests. |
| Frontend CI (MF-044) | `.github/workflows/web-ci.yml` | changes under `web/` | `npm ci`, lint, Vitest, production build, then TypeScript validation. |
| Images (MF-045) | `.github/workflows/images.yml` | pushes to `main`, `v*` tags, pull requests | Builds `mlops-serving` and `mlops-trainer`, fails on fixable critical vulnerabilities found by Trivy, uploads the full report, and (except on pull requests) publishes to GitHub Container Registry. |
| Staging (MF-046) | `.github/workflows/staging.yml` | after a successful Images run on `main`, or manually with two digests | Deploys the just-published images by digest to a fresh staging stack on the runner and smoke-tests them. |

## Image tags and digests

Published images live at `ghcr.io/<owner>/mlops-serving` and
`ghcr.io/<owner>/mlops-trainer` with these tags:

- `sha-<short commit>`: one per commit, never reused.
- `main`: the latest build of `main` (moves).
- `<version>`: for `v<version>` Git tags.

Each publish writes the digest reference (`…@sha256:…`) to the job summary
and a `digest-<image>` artifact. Staging and releases always use digests,
so what was scanned is exactly what runs.

## Staging smoke test

The Staging job pulls both images by digest, starts the Compose tracking
stack, trains the example project with the published trainer image,
registers the best run and promotes it through the quality gates, deploys
the published inference image, and runs:

```bash
python scripts/smoke_test.py ENDPOINT --model NAME --version VERSION
```

The smoke test checks `/health`, waits for `/ready`, confirms `/metadata`
reports the expected version, sends two instances to `/predict`, and
confirms an invalid instance gets `422`. The environment is torn down
afterwards. You can run the same script against any deployment.

The job uses the GitHub `staging` environment, so you can add required
reviewers for it in the repository settings (Settings → Environments).

## Release approvals (MF-047)

A release pins a registered model version, its source run, and the exact
inference image digest for `staging` or `production`:

1. An operator requests it (dashboard **Releases**, or `POST /api/v1/releases`).
2. An admin other than the requester approves or rejects it with a reason
   (`POST /api/v1/releases/{id}/approve` or `/reject`).
3. An operator deploys the approved release (`POST /api/v1/releases/{id}/deploy`).
   The container runs the image by digest, and each release deploys once.

Every step is stored in the release's history with actor, time, and
message, and the decision (who, when, why) is kept on the release.

## Champion and challenger (MF-060)

Each release has a role, `champion` (default) or `challenger`. When it
deploys, MLOPs records it in that role's slot for the environment and
model, with the release ID, model version, image digest, and deployment,
and moves the registry alias (`champion`/`challenger` in production,
`staging-champion`/`staging-challenger` in staging). The release it
replaces is marked `superseded`. A production champion must already be the
registry `champion`, so it has passed the quality gates.

`GET /api/v1/release-slots` (and the dashboard's **Releases** page) shows
both versions with their deployment status and what each alias resolves
to.
