# Contributing

Thanks for helping. This page covers setting up, making a change, and the
checks a change has to pass.

## Set up

You need Python 3.11 or newer, Docker, and Git. Node 22 is needed for the
dashboard, kind for Kubernetes work, and nothing else is installed on the
host: Terraform, Trivy, gitleaks, and kubeconform all run in Docker.

```bash
python3 -m venv .venv && source .venv/bin/activate
make install            # editable install with development tools
pre-commit install      # Ruff, formatting, and mypy on every commit
make data               # the example dataset
```

## Repository layout

| Path | What it holds |
| --- | --- |
| `src/mlops_platform/` | Core library, CLI (`cli.py`), control API (`api/`), inference service (`serving/`), database and migrations |
| `tests/` | Unit tests; `tests/integration/` holds Docker tests that run only with `MLOPS_DOCKER_TESTS=1` |
| `web/` | Next.js dashboard; see [web/README.md](web/README.md) |
| `docker/` | Dockerfiles for the training, serving, API, and MLflow images, plus the pinned `requirements.lock` |
| `k8s/` | kind manifests (`inference`, `monitoring`, `loadtest`) and AKS manifests (`azure`) |
| `infra/azure/` | Terraform for Azure, with tests in `infra/azure/tests` |
| `scripts/` | Checks and reports run by Make targets |
| `docs/` | Guides and design; `docs/reference/` is generated |

## Make a change

1. Pick an issue (each user story is one) and read its acceptance criteria.
2. Make the smallest change that meets them, with tests.
3. Update the docs the change affects. If you changed a CLI command or an
   API route, run `make docs` to regenerate the reference.
4. Run the checks below, then open a pull request that says what you
   verified and how.

### Conventions

- **CLI:** Typer commands in `cli.py`. Raise an `MLOPsError` subclass from
  `errors.py` for expected failures; the CLI maps each to an exit code.
  Give every command help text and an example.
- **API:** add routes to the `router` in `api/app.py`. The router checks
  roles for you (GET needs viewer, other methods need operator); use
  `require_admin` for admin-only actions. Request models extend `_Strict`
  so unknown fields are rejected. The failure sweep in
  `tests/test_failures.py` covers new write routes automatically.
- **Database:** never change a table by hand. Add an Alembic revision in
  `src/mlops_platform/migrations/versions/` (copy `0002_token_expiry.py`),
  write SQL with `?` placeholders through `Database`, and run `make
  db-test` to check it on PostgreSQL as well as SQLite.
- **Paths from callers:** pass them through `ensure_allowed_path` so the
  API cannot be used to read arbitrary files.
- **Kubernetes manifests:** run as non-root with a read-only root
  filesystem, dropped capabilities, and resource limits. `make
  config-scan` must stay clean.
- **Dependencies:** add Python dependencies to `pyproject.toml` and pin
  them in `docker/requirements.lock`; pin images by digest.
- **Secrets:** never commit them. Use the `*.example` files and keep real
  values in the ignored copies.

## Checks

| Command | What it runs | Time |
| --- | --- | --- |
| `make check` | Ruff, format check, mypy, and the unit tests in parallel | about 2 minutes |
| `make db-test` | Database tests against a throwaway PostgreSQL container | under a minute |
| `make blob-test` | MLflow artifacts in Azurite survive restarts | about a minute |
| `make serving-test`, `make e2e-test` | Docker integration tests | a few minutes |
| `make k8s-test`, `make canary-test`, `make drift-test` | kind cluster checks | a few minutes each |
| `make azure-test`, `make azure-k8s-check` | Terraform tests and AKS manifest validation | about a minute |
| `make security-scan` | gitleaks, Trivy configuration, and Trivy image scans | a few minutes |
| `cd web && npm run lint && npm run typecheck && npm test` | Dashboard checks | under a minute |

CI runs the same checks: see [CI/CD](docs/ci-cd.md).

## Commits

Write commit subjects in the imperative with a type prefix, such as
`feat: add drift alerts` or `fix: keep 503 on MLflow outages`, and mention
the story ID when there is one.
