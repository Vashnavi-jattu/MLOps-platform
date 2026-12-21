# Deploying to Azure

How to provision and run the hosted platform designed in
[`azure-architecture.md`](azure-architecture.md). **Status:** the Terraform
passes `terraform validate`, a mocked plan with security assertions, and a
Trivy misconfiguration scan with no high or critical findings, in CI and
locally. It has **not** been applied to a real subscription yet, so the
steps below that create resources are unverified.

## What gets created (MF-071)

[`infra/azure`](../infra/azure) has one root configuration and six modules.
Everything goes into the resource group `rg-mlops`.

| Module | Resources | Least-privilege notes |
| --- | --- | --- |
| `network` | VNet `10.20.0.0/16`; subnets for AKS, PostgreSQL (delegated), and private endpoints; NSG allowing only 80/443 inbound; private DNS zones | Databases and storage are reachable only inside the VNet. |
| `registry` | Container Registry (Basic) | Admin user and anonymous pull off; access only through role assignments. |
| `data` | PostgreSQL Flexible Server 16 (Burstable B1ms, 32 GB, 7-day backups) with `mlflow` and `platform` databases; Storage account with a `mlflow-artifacts` container (versioning, 7-day soft delete); Key Vault (RBAC) with the database password; private endpoints for Blob and Key Vault | No public network access for PostgreSQL or Blob Storage; shared keys disabled; Key Vault reachable only from `operator_ip_ranges` and the VNet. The PostgreSQL password is generated as an ephemeral value and written with write-only arguments, so it is **never stored in Terraform state**. |
| `aks` | AKS (Free tier, Cilium network policy, 2–4 `D2s_v5` nodes), static ingress IP, workload identity for MLflow and the control API | API server reachable only from `operator_ip_ranges`. Kubelets get only `AcrPull`. The workload identity gets `Storage Blob Data Contributor` on the one artifacts container and `Key Vault Secrets User`, nothing else. Inference pods get no Azure identity. |
| `web` | App Service plan (Linux B1) and web app for the dashboard | HTTPS only, TLS 1.2+, FTP and Web Deploy basic auth off; it holds no secrets. |
| `cicd` | Identity for GitHub Actions with an OIDC federated credential | Only jobs in the repository's `azure` environment; `AcrPush` only. |

Also created: a Log Analytics workspace (30-day retention, 1 GB/day cap)
and a monthly budget with email alerts at 50%, 80%, and 100%.

## Checks that need no account

```bash
make azure-test        # fmt, validate, and mocked-plan security tests
```

The tests assert that PostgreSQL and Blob Storage are private, shared keys
are off, Key Vault denies unknown networks, backups are kept, the budget
has three alerts, and `0.0.0.0/0` is rejected for operator access.
Terraform cannot mock the identity AKS returns, so the `aks` module is
covered by `validate` and the real plan only.

## Provisioning (needs your subscription)

1. Install the tools and sign in:

   ```bash
   brew install azure-cli terraform
   az login
   az account set --subscription "<subscription id>"
   ```

2. Create the state storage once (state is remote and locked):

   ```bash
   az group create --name rg-mlops-tfstate --location canadacentral
   az storage account create --name <unique name> --resource-group rg-mlops-tfstate \
     --sku Standard_LRS --min-tls-version TLS1_2 --allow-blob-public-access false
   az storage container create --name tfstate --account-name <unique name> --auth-mode login
   ```

   Give yourself `Storage Blob Data Contributor` on that account, then copy
   `infra/azure/backend.hcl.example` to `backend.hcl` and fill it in.

3. Copy `infra/azure/terraform.tfvars.example` to `terraform.tfvars` (both
   gitignored) and set the subscription, your public IP, the API URL, budget
   emails, and the budget start date.

4. Review the plan before applying anything:

   ```bash
   make azure-plan
   cd infra/azure && terraform apply mlops.tfplan
   ```

5. Pause or remove it when not in use: `make azure-stop` / `make azure-start`,
   or `terraform destroy` (see the shutdown plan in
   [`azure-architecture.md`](azure-architecture.md)).

To rotate the database password, increase `postgres_password_version` and
apply; PostgreSQL and Key Vault receive the new value together.
