# Changelog

## 1.0.0 (unreleased)

The first complete release: every user story from MF-001 to MF-080 except
the live Azure check.

### Added

- **Training and tracking:** typed project config, dataset schema checks,
  leak-free preprocessing, seeded logistic regression and random forest,
  reproducible bundles, and MLflow tracking on PostgreSQL with S3 or Azure
  Blob artifacts.
- **Registry:** model versions with lineage, champion and challenger
  aliases, and quality gates on promotion.
- **Serving:** one inference image for any compatible model, strict
  payload validation, probes, Prometheus metrics, and privacy-preserving
  input aggregates.
- **Control plane:** Typer CLI, FastAPI control API with async operations,
  roles, expiring tokens, an audit log, and a Next.js dashboard.
- **Releases:** digest-pinned releases with two-person approval, weighted
  canaries, progressive rollout with automatic rollback, and slot
  rollback.
- **Operations:** kind cluster, autoscaling, k6 load tests, alerts, PSI
  drift checks, and Grafana dashboards.
- **Cloud:** Terraform for AKS, PostgreSQL, Blob Storage, Key Vault, ACR,
  App Service, and a budget, with private networking and workload
  identity; AKS manifests and a packaged dashboard.
- **Security:** an audit with fixes, failure tests across every write
  route, and secret, configuration, and image scans in CI.
- **Documentation:** architecture, operations, troubleshooting,
  contributing, and a generated CLI and REST API reference.

### Known limitations

- The Azure deployment is tested with Terraform mock tests and manifest
  validation but has not been applied to a live subscription (MF-075).
- The inference service has no authentication in the demo; put a gateway
  in front for private use.
- The control API runs background work in a thread pool, so training that
  is running when the API restarts is lost and must be started again.
- SQLite supports a single API process; use PostgreSQL for more.
- Four upstream Go vulnerabilities in kubectl remain until a fixed kubectl
  is released; see [security](docs/security.md).
- The platform supports tabular binary classification with scikit-learn;
  other model types need new pipeline code.
