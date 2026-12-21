# Azure deployment and cost architecture (MF-070)

This is the design for the hosted release (MF-071 onward). The Terraform is
in [`infra/azure`](../infra/azure), and
[`azure-deployment.md`](azure-deployment.md) explains how to use it. Nothing is
deployed yet. Prices are USD retail list prices for **Canada Central**,
read from the public [Azure Retail Prices API](https://prices.azure.com/api/retail/prices)
on 2026-12-05. They exclude tax, discounts, credits, and data transfer.
Check them in the [Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/)
before committing.

## Architecture

```mermaid
flowchart LR
    user[Operator browser] -->|HTTPS| web[App Service<br/>Next.js dashboard]
    web -->|HTTPS /api/v1| ingress
    client[Prediction clients] -->|HTTPS| ingress

    subgraph vnet[Virtual network 10.20.0.0/16]
      subgraph aks[AKS cluster, snet-aks]
        ingress[Ingress + canary gateway] --> api[Control API]
        ingress --> inf[Inference pods<br/>champion / challenger]
        api --> mlflow[MLflow server]
        inf --> mlflow
        prom[Prometheus / Grafana / Alertmanager]
      end
      pg[(PostgreSQL Flexible Server<br/>snet-db, private access)]
    end

    mlflow --> pg
    api --> pg
    mlflow -->|private endpoint| blob[(Blob Storage<br/>MLflow artifacts)]
    aks -->|managed identity, AcrPull| acr[(Container Registry)]
    aks -->|Key Vault CSI driver| kv[(Key Vault)]
    aks --> logs[Log Analytics]
    gh[GitHub Actions] -->|OIDC federated identity| acr
```

## Components

| Area | Choice | Why |
| --- | --- | --- |
| Compute | **AKS**, Free control-plane tier, one system node pool of 2 × `Standard_D2s_v5` (2 vCPU, 8 GiB), cluster autoscaler 1–4 nodes | Runs the same manifests, adapter, gateway, HPA, and probes verified on kind (MF-048 to MF-065). |
| Images | **Azure Container Registry**, Basic | Holds `mlops-serving` and `mlops-trainer`, pulled by digest; AKS pulls with its managed identity (AcrPull). |
| Database | **Azure Database for PostgreSQL Flexible Server**, Burstable, 32 GB storage, private access in the VNet | MLflow tracking and registry metadata, and the platform store (replacing SQLite). |
| Artifacts | **Blob Storage**, Hot LRS, private endpoint | MLflow artifacts (models, evaluation files, references), replacing SeaweedFS. |
| Dashboard | **App Service**, Linux B1 | Hosts the Next.js app; talks only to the control API. |
| Secrets | **Key Vault**, Standard, mounted into pods with the Secrets Store CSI driver | Database password, API token pepper, Grafana admin password; nothing in Git or images. |
| Observability | In-cluster Prometheus, Grafana, Alertmanager (as on kind), plus **Log Analytics** for container logs | Keeps the verified dashboards and alert rules; Log Analytics for audit and debugging. |
| CI/CD | GitHub Actions with OIDC federated credentials | No long-lived cloud secrets in GitHub. |

## Networking

- One virtual network, `10.20.0.0/16`: `snet-aks` (`10.20.0.0/22`, Azure CNI
  Overlay), `snet-db` (`10.20.8.0/24`, delegated to PostgreSQL), and
  `snet-endpoints` (`10.20.9.0/24`, private endpoints for Blob Storage and
  Key Vault).
- PostgreSQL, Blob Storage, and Key Vault have **no public access**; they
  resolve through private DNS zones linked to the VNet.
- One public entry point: the AKS ingress (Standard Load Balancer, one static
  public IP) with TLS from cert-manager and Let's Encrypt. Only `/api/v1`,
  `/predict` (through the canary gateway), and Grafana (behind sign-in) are
  routed.
- Network policies (as in `k8s/inference/networkpolicy.yaml`) limit pod
  traffic; NSGs allow only 80/443 inbound to the load balancer.

## Security

- **Identity:** AKS workload identity for pods that reach Azure (MLflow to
  Blob Storage, Key Vault CSI); no storage keys in pods. GitHub Actions
  signs in through OIDC and can only push images; an operator deploys them,
  because the AKS API server accepts operator addresses only.
- **Access:** the control API keeps its token roles (MF-042); Microsoft
  Entra ID sign-in for the dashboard is a later improvement. Kubernetes RBAC
  as in MF-051 (deployer account limited to the `mlops` namespace).
- **Supply chain:** images are Trivy-scanned in CI (MF-045) and deployed by
  digest; releases need an admin's approval (MF-047).
- **Data:** encryption at rest is on by default for PostgreSQL, Blob Storage,
  and managed disks; TLS everywhere in transit. Inference keeps only binned
  aggregates, no raw inputs (MF-067).
- **Audit:** the platform audit log (MF-042) plus Azure Activity Log and
  container logs in Log Analytics.

## Monthly cost estimate

Assumes 730 hours a month, a small demo load, and the listed sizes.

| Item | Unit price (Canada Central) | Always on | Part time (40 h/month) |
| --- | --- | ---: | ---: |
| AKS control plane, Free tier | $0 (Standard tier with uptime SLA: $0.10/h) | $0.00 | $0.00 |
| 2 × `Standard_D2s_v5` Linux nodes | $0.107/h each | $156.22 | $8.56 |
| PostgreSQL Flexible, Burstable compute (meter "Basic", BS series) | $0.0187/h | $13.65 | $0.75 |
| PostgreSQL storage, 32 GB | $0.1265/GB-month | $4.05 | $4.05 |
| Blob Storage, Hot LRS, 20 GB | $0.02/GB-month | $0.40 | $0.40 |
| Container Registry, Basic | $0.1666/day | $5.07 | $5.07 |
| Standard static public IP | $0.006/h | $4.38 | $4.38 |
| App Service, Linux B1 | $0.018/h | $13.14 | $13.14 |
| Log Analytics, about 3 GB ingested | first 5 GB/month free, then $2.76/GB | $0.00 | $0.00 |
| Key Vault, Standard | $0.03 per 10,000 operations | < $0.10 | < $0.10 |
| **Total (excluding load balancer and data transfer)** | | **≈ $197** | **≈ $36** |

Not included because the price could not be read from the API at the time:
the AKS Standard Load Balancer (charged per hour and per rule) and outbound
data transfer. Add them from the pricing calculator. The API also listed an
AKS meter named "FreeTierInfrastructureCost" ($0.05/h); confirm whether it
applies to new Free-tier clusters before relying on a $0 control plane.

**Cheaper options:** Spot `D2s_v5` nodes list at $0.0347/h (about $51 for
two nodes always on) for interruptible demo workloads, and the dashboard can
run on the Free App Service tier or as a static export. Production use
would add the AKS Standard tier ($73/month) for the uptime SLA and zone
redundancy for PostgreSQL.

## Shutdown plan

The goal is to pay only while the platform is in use.

1. **Daily stop** (`make azure-stop`, MF-071): `az aks stop` (nodes and
   control plane stop; disks and the load balancer remain) and
   `az postgres flexible-server stop` (compute stops; storage is still
   billed). Restart with `az aks start` and
   `az postgres flexible-server start`.
2. **Budget guard:** an Azure budget on the resource group at $40/month with
   email alerts at 50%, 80%, and 100%.
3. **Full teardown:** everything lives in one resource group, `rg-mlops`.
   `terraform destroy` (MF-071) or `az group delete --name rg-mlops` removes
   every billed resource. Export the MLflow database and artifacts first if
   they are needed.
4. **Leftover check:** after teardown, the Cost Management view of the
   subscription should show no charges for `rg-mlops` on the following day.

PostgreSQL Flexible Server restarts automatically after 7 days in the
stopped state, so long pauses should use a full teardown instead.

## Open decisions

- Region: Canada Central is assumed for latency and data residency; change
  it before provisioning if needed.
- Whether the control API and MLflow run in AKS (as above) or on App
  Service; AKS keeps one runtime for everything verified locally.
- Dashboard sign-in through Microsoft Entra ID instead of API tokens.
