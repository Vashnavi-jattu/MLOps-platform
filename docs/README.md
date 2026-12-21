# Documentation

## Start here

- [Project README](../README.md): what MLOPs is and the quick start
- [Lifecycle demonstration](demo/README.md): one recorded run of the whole lifecycle with screenshots
- [Architecture](architecture.md): components, data flows, and where each runs
- [Operations guide](operations.md): configuration, access, releases, backups, upgrades
- [Troubleshooting](troubleshooting.md): symptoms and fixes
- [Contributing](../CONTRIBUTING.md): setup, conventions, and checks

## Using the platform

- [CLI guide](cli.md): workflow, exit codes, quality gates, Docker training
- [CLI reference](reference/cli.md): every command and option (generated)
- [REST API reference](reference/api.md): every route and its role (generated), with [`openapi.json`](reference/openapi.json)
- [Interface and data contracts](api-contract.md): `mlops.yaml` fields, domain records, and error shapes
- [Dashboard](../web/README.md)

## Lifecycle stages

- [Dataset](dataset.md): source, license, schema, and validation
- [Experiment tracking](experiment-tracking.md): the MLflow stack, runs, comparison, and registration
- [Kubernetes](kubernetes.md): the kind cluster, inference Deployment, probes, and recovery
- [Monitoring](monitoring.md): metrics, Grafana, autoscaling, load tests, and alerts
- [Releases and drift](releases-and-drift.md): canaries, progressive rollout, rollback, and drift checks
- [CI/CD](ci-cd.md): workflows, image digests, staging, and release approvals

## Cloud and security

- [Azure architecture](azure-architecture.md): design, security, and cost
- [Azure deployment](azure-deployment.md): Terraform, AKS manifests, and the hosted dashboard
- [Security](security.md): controls, audit findings, failure tests, and scans

## Background

- [Product specification](product-specification.md)
- [Design decisions](design-decisions.md)
- Reports from measured runs: [autoscaling](reports/autoscaling.md),
  [canary split](reports/canary-split.md),
  [canary promotion](reports/canary-promotion.md),
  [canary rollback](reports/canary-rollback.md),
  [drift simulation](reports/drift-simulation.md)
