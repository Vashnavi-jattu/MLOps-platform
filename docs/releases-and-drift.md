# Canary releases, rollback, and drift monitoring

Stories MF-061 to MF-069. Canary routing runs on the local kind cluster
([`kubernetes.md`](kubernetes.md)); drift monitoring works with any
deployment.

## Canary routing (MF-061)

```bash
mlops deploy iranian-churn-classifier 1 -c examples/mlops.yaml --backend kubernetes   # champion
mlops deploy iranian-churn-classifier 2 -c examples/mlops.yaml --backend kubernetes   # challenger
mlops canary route CHAMPION_ID CHALLENGER_ID --percent 10
mlops canary status
```

The gateway (`mlops-gateway`, http://localhost:8092) is one unprivileged
nginx pod that splits traffic between the two deployments' Services with
smooth weighted round-robin. Each response carries `X-Mlops-Upstream`, and
the inference body names the model version. Changing the split rolls the
gateway with a pre-stop delay, so no requests are dropped.

Measured with `make canary-split-test CHAMPION=... CHALLENGER=...` over
1,000 predictions at 90/10: 900 to the champion and 100 to the challenger,
none failed ([`reports/canary-split.md`](reports/canary-split.md)).

## Per-version comparison (MF-063)

Request, latency, and error metrics carry `model_version`, which stays
bounded because each pod serves one version. Grafana's "Champion vs
challenger" row shows requests per second, 5xx rate, and P95 by version,
and the CLI prints the same from Prometheus:

```bash
mlops canary compare 1 2 --window 5m
```

## Progressive rollout (MF-062) and automatic rollback (MF-065)

```bash
mlops canary rollout CHAMPION_ID CHALLENGER_ID \
  --stages 10,25,50,100 --window 30 --max-error-rate 0.02 --max-p95-ms 500 --min-requests 10
mlops canary history
```

After each stage's window, the challenger must pass four gates: rollout
complete, at least `--min-requests` predictions served, 5xx share at most
`--max-error-rate`, and P95 at most `--max-p95-ms`. If all stages pass, the
challenger serves 100% alone. If any gate fails, the gateway goes straight
back to the champion, the run records which gates failed with the measured
values, and it times the recovery until 20 consecutive gateway predictions
come from the champion.

| Test | Command | Result on kind |
| --- | --- | --- |
| Healthy challenger | `make canary-test CHAMPION=... CHALLENGER=...` | Passed 10/25/50/100% and was promoted ([report](reports/canary-promotion.md)) |
| Challenger with a 30% injected error rate | `make canary-rollback-test CHAMPION=... CHALLENGER=...` | Failed the 10% stage (15% 5xx against a 2% limit), rolled back, champion-only traffic verified 11.3 s after detection ([report](reports/canary-rollback.md)) |

## Release rollback (MF-064)

```bash
mlops releases rollback iranian-churn-classifier --reason "errors after v2" \
  --environment production --role champion
```

or `POST /api/v1/releases/rollback`. It restores the previous healthy
release in that slot: the same model version and image digest on the
runtime the release used. It waits for the rollout and readiness, checks
the serving version and a live prediction, moves the slot and registry
alias back, stops the rolled-back deployment, and records the reason in both
releases' history and in the audit log.

## Drift monitoring

### Reference distributions (MF-066)

Every training run saves `monitoring/reference.json`: per-feature bins and
the share of training rows in each (up to 10 quantile bins for numeric
features, categories for coded ones), summary statistics, the target's
schema and class balance, the predicted-probability distribution on
held-out rows, and the dataset SHA256 and row count. Models trained before
MF-066 have no reference; retrain them to enable drift checks.

### Live aggregates and privacy (MF-067)

The inference service never stores or logs request values. Each input is
reduced to one bin index per feature as soon as it arrives, and only counts
are kept:

- per feature, inputs per reference bin, and unseen category codes;
- predicted probabilities per 0.1-wide bin.

Counts are kept in hourly buckets for `MLOPS_MONITORING_RETENTION_HOURS`
(default 24) and then discarded; a restart starts from zero. They are
available at `GET /monitoring/aggregates?window_hours=N` on the deployment
and as the Prometheus counters `mlops_inference_feature_bin_total` and
`mlops_inference_prediction_bin_total` (bounded labels: feature and bin).

### Drift metric (MF-068)

For each feature, the Population Stability Index compares live bin shares
`a` with the training shares `e`:

```text
PSI = Σ (a_i − e_i) × ln(a_i / e_i)       (shares floored at 0.0001)
```

| PSI | Status |
| --- | --- |
| below 0.1 | stable |
| 0.1 to 0.25 | warning |
| 0.25 or more | drift |
| fewer than 100 inputs | insufficient data (not judged) |

```bash
mlops drift check DEPLOYMENT_ID --window-hours 1
```

or `POST /api/v1/deployments/{id}/drift/check`. Results are stored with the
reference's dataset version and thresholds.

**Synthetic drift test.** `make drift-test MODEL=iranian-churn-classifier
VERSION=3` deploys the model twice and sends 600 held-out rows (seed 7) to
one, and the same rows with `Seconds of Use` tripled and every customer
marked as complaining to the other. Reference-like traffic was stable (all
PSI ≤ 0.06); the shifted traffic flagged drift on exactly the two changed
features (`Complains` PSI 10.67, `Seconds of Use` 0.96)
([`reports/drift-simulation.md`](reports/drift-simulation.md)).

### Drift dashboard (MF-069)

The dashboard's **Drift** page picks a healthy deployment, runs a check over
1, 6, or 24 hours, and shows the overall status, the reference period
(training run, rows, dataset version, save time), every feature's PSI and
status with training-vs-live bars per bin, and an alert history of past
checks with their flagged features.
