# Lifecycle demonstration

Recorded by `make demo` on 2026-12-21T22:40:55+00:00 against the local stack: Docker Compose MLflow, a kind cluster, and Prometheus and Grafana. Every number below came from the run; the full command output is in `demo.log`.

## 1. Train

`mlops train -c examples/mlops.yaml` trained every configured model on the Iranian Churn data (dataset SHA-256 `90d5fb6bd1630cd4…`) and logged each run to MLflow. Test-set metrics:

| Model | Run | ROC AUC | F1 | Precision | Recall | Time |
| --- | --- | --- | --- | --- | --- | --- |
| logistic_regression | `2191adafd176` | 0.919 | 0.547 | 0.804 | 0.414 | 3.5 s |
| random_forest | `0caecef6505f` | 0.983 | 0.859 | 0.891 | 0.828 | 3.5 s |

## 2. Register and promote

The best run (`random_forest`, ROC AUC 0.983) became `iranian-churn-classifier` version **9** and was promoted to `champion` after the quality gates passed.

| Gate | Passed | Detail |
| --- | --- | --- |
| schema | yes | Signature has the 13 features. |
| min:test_f1 | yes | test_f1 0.8586 >= minimum 0.5000. |
| min:test_roc_auc | yes | test_roc_auc 0.9833 >= minimum 0.7500. |
| regression:test_f1 | yes | test_f1 0.8586 vs baseline v7 0.8586 (drop 0.0000, allowed 0.0200). |
| regression:test_roc_auc | yes | test_roc_auc 0.9833 vs baseline v7 0.9833 (drop 0.0000, allowed 0.0100). |

## 3. Deploy and predict

`mlops deploy --backend kubernetes` created deployment `998d1cd1e144` on the kind cluster at `http://127.0.0.1:8100`, serving version 9. Predictions for [`examples/predict.json`](../../examples/predict.json):

| Instance | Churn label | Probability |
| --- | --- | --- |
| 1 | 0 | 0.005 |
| 2 | 0 | 0.000 |

200 sequential single-row predictions from the host took 19.4 ms at the median, 25.6 ms at P95, and 44.8 ms at most.

## 4. Canary release

A challenger trained with another seed became version **10** (ROC AUC 0.984) and was deployed as `7d6071b12342`. With live traffic through the gateway, `mlops canary rollout` moved it through 10, 25, 50, and 100 percent, checking error rate and P95 latency at each stage, and promoted it. Stage by stage: [canary-promotion.md](canary-promotion.md).

## 5. Automatic rollback

Next, version 9 was sent through a canary again with 30 percent of its predictions forced to fail (test-only fault injection). The first stage's error-rate gate failed, the gateway returned all traffic to the healthy release, and the run recorded the failure and the recovery time: [canary-rollback.md](canary-rollback.md).

## 6. Monitoring

Prometheus over the last 15m, per model version. The 5xx share of version 9 includes the injected failures from step 5.

| Version | Requests | 5xx share | P95 latency (ms) |
| --- | --- | --- | --- |
| 10 | 1061 | 0.0% | 25 |
| 9 | 787 | 1.2% | 25 |

## 7. Drift check

`mlops drift check` compared the inputs version 10 received with its training reference using PSI. Overall status: **drift** across 877 predictions. Highest-PSI features:

| Feature | PSI | Status |
| --- | --- | --- |
| Call Failure | 8.435 | drift |
| Frequency of use | 8.345 | drift |
| Seconds of Use | 8.283 | drift |
| Customer Value | 8.283 | drift |
| Frequency of SMS | 8.245 | drift |

This is expected here: the canary traffic in steps 4 and 5 repeats one fixed instance, so the live inputs look nothing like the training data. It shows the check catching a shifted input distribution.

## 8. Screenshots

### mlflow

![mlflow](mlflow.png)

### grafana

![grafana](grafana.png)

### dashboard-experiments

![dashboard-experiments](dashboard-experiments.png)

### dashboard-models

![dashboard-models](dashboard-models.png)

### dashboard-deployments

![dashboard-deployments](dashboard-deployments.png)

### dashboard-drift

![dashboard-drift](dashboard-drift.png)
