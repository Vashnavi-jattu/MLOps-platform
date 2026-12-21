# Use the Python interpreter from the active virtual environment.
PYTHON ?= python

.PHONY: install data services-up services-down services-logs services-check services-verify docker-train-lock docker-train-build docker-train docker-train-test serving-build serving-test e2e-test kind-up kind-down kind-sample k8s-deploy k8s-test k8s-probe-test k8s-config-test k8s-recovery-test monitoring-up k8s-hpa load-test alert-test autoscale-report canary-split-test canary-test canary-rollback-test drift-test load-test-cluster azure-validate azure-test azure-plan azure-stop azure-start db-test blob-test api-build azure-k8s-check azure-push azure-render azure-deploy web-package secrets-scan config-scan image-scan security-scan demo quickstart-check docs lint format-check typecheck test check

install:
	$(PYTHON) -m pip install -e ".[dev]"

# Download the CC BY 4.0 Iranian Churn CSV used by examples/mlops.yaml.
data:
	$(PYTHON) scripts/download_dataset.py

# Start PostgreSQL, MinIO, and the MLflow server (see docs/experiment-tracking.md).
services-up:
	test -f .env || cp .env.example .env
	docker compose up -d --build --wait

# Stop the stack; named volumes keep tracking data for the next start.
services-down:
	docker compose down

services-logs:
	docker compose logs --tail=100

# Confirm the MLflow REST API and web UI respond.
services-check:
	$(PYTHON) scripts/check_mlflow.py

# Log a run, restart the stack, and confirm the run and artifact remain.
services-verify:
	$(PYTHON) scripts/verify_tracking_persistence.py log
	docker compose down
	docker compose up -d --wait
	$(PYTHON) scripts/verify_tracking_persistence.py check

# Pin the training image's dependencies inside its own base image.
TRAIN_BASE = python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
docker-train-lock:
	docker run --rm -v "$(CURDIR):/src:ro" $(TRAIN_BASE) sh -c "cp -r /src/pyproject.toml /src/README.md /src/src /tmp/ && cd /tmp && pip install -q --root-user-action=ignore --disable-pip-version-check . && pip freeze --exclude mlops-platform" > docker/requirements.lock

# Build the training image with the current commit recorded for lineage.
docker-train-build:
	GIT_SHA=$$(git rev-parse HEAD) GIT_DIRTY=$$(test -z "$$(git status --porcelain --untracked-files=no)" && echo false || echo true) docker compose --profile training build trainer

# Train examples/mlops.yaml in the container against the Compose MLflow.
docker-train: docker-train-build
	docker compose --profile training run --rm trainer

# End-to-end check: containerized training, then retrieval after exit.
docker-train-test: docker-train-build
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration/test_container_training.py -v

# Build the reusable inference image (MF-034).
serving-build:
	docker build --load -f docker/serving/Dockerfile --build-arg GIT_SHA=$$(git rev-parse HEAD) -t mlops-serving:0.1.0 .

# Container checks for the inference image (needs the Compose stack and a
# registered model; see tests/integration/test_serving_container.py).
serving-test: serving-build
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration/test_serving_container.py -v

# Full train -> register -> promote -> deploy -> predict workflow (MF-036).
e2e-test: serving-build
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration/test_e2e_workflow.py -v

# ---------------------------------------------- local Kubernetes (MF-048-050)
KIND_CLUSTER = mlops
MODEL ?= iranian-churn-classifier
VERSION ?= 1

# Create the kind cluster (needs Docker and `brew install kind`).
kind-up:
	kind get clusters | grep -qx $(KIND_CLUSTER) || kind create cluster --config k8s/kind-config.yaml
	kubectl --context kind-$(KIND_CLUSTER) wait --for=condition=Ready node --all --timeout=180s

kind-down:
	kind delete cluster --name $(KIND_CLUSTER)

# Deploy the sample app and check it answers on http://localhost:8090.
kind-sample: kind-up
	kubectl --context kind-$(KIND_CLUSTER) apply -f k8s/sample/hello.yaml
	kubectl --context kind-$(KIND_CLUSTER) -n mlops-sample rollout status deploy/hello --timeout=180s
	for i in $$(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:8090/ && echo "Sample app answers on http://localhost:8090" && exit 0; sleep 1; done; exit 1

# Serve a registered model version from Kubernetes on http://localhost:8091.
k8s-deploy: kind-up serving-build
	kind load docker-image mlops-serving:0.1.0 --name $(KIND_CLUSTER)
	test -f k8s/inference/secrets.env || cp k8s/inference/secrets.env.example k8s/inference/secrets.env
	kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/inference
	kubectl --context kind-$(KIND_CLUSTER) -n mlops patch configmap mlops-inference --type merge -p '{"data":{"MLOPS_MODEL_NAME":"$(MODEL)","MLOPS_MODEL_VERSION":"$(VERSION)"}}'
	kubectl --context kind-$(KIND_CLUSTER) -n mlops rollout restart deploy/mlops-inference
	kubectl --context kind-$(KIND_CLUSTER) -n mlops rollout status deploy/mlops-inference --timeout=300s

# Smoke test the Kubernetes Service (MF-049).
k8s-test:
	$(PYTHON) scripts/smoke_test.py http://127.0.0.1:8091 --model $(MODEL) --version $(VERSION)

# Resources, config, secrets, and least-privilege access (MF-051).
k8s-config-test:
	$(PYTHON) scripts/k8s_config_check.py --context kind-$(KIND_CLUSTER)

# Reproducible k6 load test (MF-057); PROFILE=smoke|light|medium|heavy|ramp.
PROFILE ?= smoke
TARGET ?= http://host.docker.internal:8091
K6_IMAGE = grafana/k6:2.4.0
load-test:
	mkdir -p loadtest/results
	docker run --rm -i -v "$(CURDIR)/loadtest:/scripts:ro" -v "$(CURDIR)/loadtest/results:/results" \
	  -e PROFILE=$(PROFILE) -e TARGET=$(TARGET) $(K6_IMAGE) run --quiet /scripts/inference.js

# Trigger each alert under controlled faults (MF-059).
alert-test:
	$(PYTHON) scripts/alert_check.py --context kind-$(KIND_CLUSTER)

# Ramp load and record autoscaling to docs/reports/autoscaling.md (MF-058).
autoscale-report:
	$(PYTHON) scripts/autoscale_report.py

# Canary checks (MF-061, MF-062, MF-065). CHAMPION and CHALLENGER are
# Kubernetes deployment IDs serving different versions.
canary-split-test:
	$(PYTHON) scripts/canary_split_check.py $(CHAMPION) $(CHALLENGER)

canary-test:
	$(PYTHON) scripts/canary_rollout_check.py $(CHAMPION) $(CHALLENGER)

canary-rollback-test:
	$(PYTHON) scripts/canary_rollout_check.py $(CHAMPION) $(CHALLENGER) --fault-error-rate 0.3 --report docs/reports/canary-rollback.md

# Synthetic drift test on the real dataset (MF-068); needs a model version
# trained after MF-066, e.g. make drift-test MODEL=iranian-churn-classifier VERSION=3
drift-test:
	$(PYTHON) scripts/drift_simulation.py $(MODEL) $(VERSION)

# The same k6 profiles from inside the cluster, straight to the Service.
load-test-cluster:
	kubectl --context kind-$(KIND_CLUSTER) -n mlops delete job k6-load --ignore-not-found >/dev/null
	kubectl --context kind-$(KIND_CLUSTER) -n mlops create configmap k6-script --from-file=inference.js=loadtest/inference.js --dry-run=client -o yaml | kubectl --context kind-$(KIND_CLUSTER) apply -f - >/dev/null
	sed 's/PROFILE_PLACEHOLDER/$(PROFILE)/' k8s/loadtest/k6-job.yaml | kubectl --context kind-$(KIND_CLUSTER) apply -f - >/dev/null
	kubectl --context kind-$(KIND_CLUSTER) -n mlops wait --for=condition=complete job/k6-load --timeout=900s >/dev/null || true
	kubectl --context kind-$(KIND_CLUSTER) -n mlops logs job/k6-load | grep "profile="

# Change the autoscaler's replica limits (MF-056).
HPA_MIN ?= 2
HPA_MAX ?= 10
k8s-hpa:
	kubectl --context kind-$(KIND_CLUSTER) -n mlops patch hpa mlops-inference --type merge -p '{"spec":{"minReplicas":$(HPA_MIN),"maxReplicas":$(HPA_MAX)}}'
	kubectl --context kind-$(KIND_CLUSTER) -n mlops get hpa mlops-inference

# Prometheus, Grafana, Alertmanager, kube-state-metrics, and Metrics Server.
monitoring-up: kind-up
	test -f k8s/monitoring/grafana.env || cp k8s/monitoring/grafana.env.example k8s/monitoring/grafana.env
	kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/metrics-server
	kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/monitoring
	kubectl --context kind-$(KIND_CLUSTER) -n monitoring rollout status deploy --timeout=300s
	kubectl --context kind-$(KIND_CLUSTER) -n kube-system rollout status deploy/metrics-server --timeout=300s
	@echo "Prometheus: http://localhost:9090  Grafana: http://localhost:3001"

# Pod recovery and failed rollout detection with rollback (MF-053).
k8s-recovery-test:
	MLFLOW_DISABLE_AGENT_HINT=1 $(PYTHON) scripts/k8s_recovery_check.py $(MODEL) $(VERSION) --context kind-$(KIND_CLUSTER)

# Controlled probe failures (MF-050); restores the deployment afterwards.
k8s-probe-test:
	$(PYTHON) scripts/k8s_probe_check.py --context kind-$(KIND_CLUSTER)

# ---------------------------------------------------------- Azure (MF-071)
# Terraform runs in its pinned container for checks that need no account.
TERRAFORM = docker run --rm -v "$(CURDIR)/infra/azure:/w" -w /w hashicorp/terraform:1.17.3
AZURE_RG ?= rg-mlops

azure-validate:
	$(TERRAFORM) init -backend=false -input=false
	$(TERRAFORM) fmt -check -recursive
	$(TERRAFORM) validate

# Plans against a mocked provider and checks the security settings.
azure-test: azure-validate
	$(TERRAFORM) test

# Real plan: needs a local terraform and `az login` (docs/azure-deployment.md).
azure-plan:
	cd infra/azure && terraform init -backend-config=backend.hcl && terraform plan -out=mlops.tfplan

# Stop or start the parts billed by the hour. Storage, the registry, the
# public IP, and the App Service plan are still billed while stopped.
azure-stop:
	az aks stop --resource-group $(AZURE_RG) --name aks-mlops
	az postgres flexible-server stop --resource-group $(AZURE_RG) --name $$(cd infra/azure && terraform output -raw postgres_server_name)

azure-start:
	az postgres flexible-server start --resource-group $(AZURE_RG) --name $$(cd infra/azure && terraform output -raw postgres_server_name)
	az aks start --resource-group $(AZURE_RG) --name aks-mlops

# Run the platform database tests against a throwaway PostgreSQL (MF-073).
# The container is started with --rm, so stopping it also cleans it up.
DB_TEST_IMAGE = postgres:16-alpine
db-test:
	docker run -d --rm --name mlops-db-test -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 $(DB_TEST_IMAGE) >/dev/null
	for i in $$(seq 1 30); do docker exec mlops-db-test pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
	MLOPS_TEST_PG_CONTAINER=mlops-db-test MLOPS_TEST_DATABASE_URL=postgresql+psycopg://postgres:test@127.0.0.1:55432/postgres $(PYTHON) -B -m pytest -n 0 tests/test_database.py -v; status=$$?; docker stop mlops-db-test >/dev/null; exit $$status

# MLflow artifacts in Blob Storage (Azurite) survive restarts (MF-073).
blob-test:
	docker compose --profile azure-local up -d --build --wait mlflow-azure
	MLFLOW_TRACKING_URI=http://localhost:5003 $(PYTHON) scripts/verify_tracking_persistence.py log
	docker compose --profile azure-local restart azurite mlflow-azure
	docker compose --profile azure-local up -d --wait mlflow-azure
	MLFLOW_TRACKING_URI=http://localhost:5003 $(PYTHON) scripts/verify_tracking_persistence.py check
	docker compose --profile azure-local stop mlflow-azure azurite

# ------------------------------------------------- AKS and dashboard (MF-072, MF-074)
api-build:
	docker build --load -f docker/api/Dockerfile --build-arg GIT_SHA=$$(git rev-parse HEAD) -t mlops-api:0.1.0 .

KUBECONFORM = docker run --rm -v "$(CURDIR)/k8s/azure/rendered-check:/m:ro" ghcr.io/yannh/kubeconform:v0.8.0
ZERO_DIGEST = sha256:0000000000000000000000000000000000000000000000000000000000000000

# Render the AKS overlay with example values and validate every manifest.
azure-k8s-check:
	$(PYTHON) scripts/render_azure_manifests.py --domain demo.example.com --acme-email ops@example.com \
	  --serving-digest $(ZERO_DIGEST) --api-digest $(ZERO_DIGEST) --mlflow-digest $(ZERO_DIGEST) \
	  --terraform-outputs k8s/azure/example-outputs.json --out k8s/azure/rendered-check
	kubectl kustomize k8s/azure/rendered-check/azure > k8s/azure/rendered-check/all.yaml
	$(KUBECONFORM) -strict -summary -ignore-missing-schemas -kubernetes-version 1.33.0 /m/all.yaml

# The steps below need `az login` and an applied Terraform (docs/azure-deployment.md).
ACR = $$(cd infra/azure && terraform output -raw registry_login_server)

# Build and push the four images (linux/amd64 for AKS); prints their digests.
azure-push:
	az acr login --name $(ACR)
	for image in serving:docker/serving/Dockerfile:. api:docker/api/Dockerfile:. trainer:docker/training/Dockerfile:. mlflow:docker/mlflow/Dockerfile:docker/mlflow; do \
	  name=$${image%%:*}; rest=$${image#*:}; file=$${rest%%:*}; ctx=$${rest#*:}; \
	  docker buildx build --platform linux/amd64 --push -f $$file -t $(ACR)/mlops-$$name:$$(git rev-parse --short HEAD) \
	    --build-arg GIT_SHA=$$(git rev-parse HEAD) --metadata-file /tmp/mlops-$$name.json $$ctx || exit 1; \
	  echo "$$name $$(python3 -c "import json; print(json.load(open('/tmp/mlops-$$name.json'))['containerimage.digest'])")"; \
	done

# DOMAIN, ACME_EMAIL, and the three digests from azure-push are required.
azure-render:
	$(PYTHON) scripts/render_azure_manifests.py --domain $(DOMAIN) --acme-email $(ACME_EMAIL) \
	  --serving-digest $(SERVING_DIGEST) --api-digest $(API_DIGEST) --mlflow-digest $(MLFLOW_DIGEST)

CERT_MANAGER = https://github.com/cert-manager/cert-manager/releases/download/v1.22.0/cert-manager.yaml
azure-deploy:
	az aks get-credentials --resource-group $(AZURE_RG) --name aks-mlops --overwrite-existing
	kubectl apply -f $(CERT_MANAGER)
	kubectl -n cert-manager rollout status deploy/cert-manager-webhook --timeout=300s
	kubectl apply -k k8s/azure/rendered/azure
	kubectl -n mlops-system rollout status deploy/mlflow --timeout=600s
	kubectl -n mlops-system rollout status deploy/mlops-api --timeout=300s
	kubectl -n mlops rollout status deploy/mlops-inference --timeout=600s

# Standalone Next.js build zipped for App Service (MF-074); API_URL is baked in.
web-package:
	cd web && npm ci && NEXT_PUBLIC_API_URL=$(API_URL) npm run build
	cd web/.next/standalone && cp -R ../static .next/static && cp -R ../../public public && zip -qr ../../dashboard.zip .
	@echo "Deploy with: az webapp deploy --resource-group $(AZURE_RG) --name <dashboard_name> --src-path web/dashboard.zip --type zip"

# ------------------------------------------------ security scans (MF-077)

TRIVY = docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$(CURDIR)":/repo:ro -v mlops-trivy-cache:/root/.cache aquasec/trivy:0.77.0
GITLEAKS = docker run --rm -v "$(CURDIR)":/repo:ro ghcr.io/gitleaks/gitleaks:v8.28.0
SCAN_IMAGES = mlops-serving:0.1.0 mlops-api:0.1.0 mlops-trainer:0.1.0 mlops-mlflow:3.18.0
TRIVY_SKIP = --skip-dirs /repo/k8s/azure/rendered --skip-dirs /repo/k8s/azure/rendered-check

# Committed secrets anywhere in Git history.
secrets-scan:
	$(GITLEAKS) git /repo --config /repo/.gitleaks.toml --redact --no-banner

# Kubernetes manifests and Dockerfiles (Terraform is scanned in azure-test CI).
config-scan:
	$(TRIVY) config --ignorefile /repo/.trivyignore.yaml $(TRIVY_SKIP) --severity HIGH,CRITICAL --exit-code 1 /repo/k8s
	$(TRIVY) config --ignorefile /repo/.trivyignore.yaml --severity HIGH,CRITICAL --exit-code 1 /repo/docker

# Fixable HIGH and CRITICAL vulnerabilities in the four images, scanned in
# parallel after one database download. Build the images first.
image-scan:
	$(TRIVY) image --download-db-only --no-progress
	pids=""; for image in $(SCAN_IMAGES); do \
	  $(TRIVY) image --cache-backend memory --skip-db-update --ignorefile /repo/.trivyignore.yaml \
	    --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --no-progress $$image & pids="$$pids $$!"; \
	done; status=0; for pid in $$pids; do wait $$pid || status=1; done; exit $$status

security-scan: secrets-scan config-scan image-scan

# Record the full lifecycle on the local stack to docs/demo (MF-079). Needs
# services-up, k8s-deploy, and monitoring-up; see scripts/lifecycle_demo.py.
demo:
	kind load docker-image mlops-serving:0.1.0 --name $(KIND_CLUSTER)
	$(PYTHON) scripts/lifecycle_demo.py

# Follow the README quick start in a fresh clone (MF-080); needs services-up.
quickstart-check:
	$(PYTHON) scripts/quickstart_check.py

# Regenerate the CLI and REST API reference in docs/reference (MF-078).
docs:
	$(PYTHON) scripts/gen_reference.py

lint:
	$(PYTHON) -m ruff check .

format-check:
	$(PYTHON) -m ruff format --check .

typecheck:
	$(PYTHON) -m mypy src

test:
	$(PYTHON) -B -m pytest

# Keep one local command for all quality checks used by CI.
check: lint format-check typecheck test
