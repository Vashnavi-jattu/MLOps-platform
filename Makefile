# Use the Python interpreter from the active virtual environment.
PYTHON ?= python

.PHONY: install data services-up services-down services-logs services-check services-verify docker-train-lock docker-train-build docker-train docker-train-test serving-build serving-test e2e-test lint format-check typecheck test check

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
TRAIN_BASE = python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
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
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration -v

# Build the reusable inference image (MF-034).
serving-build:
	docker build -f docker/serving/Dockerfile --build-arg GIT_SHA=$$(git rev-parse HEAD) -t mlops-serving:0.1.0 .

# Container checks for the inference image (needs the Compose stack and a
# registered model; see tests/integration/test_serving_container.py).
serving-test: serving-build
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration/test_serving_container.py -v

# Full train -> register -> promote -> deploy -> predict workflow (MF-036).
e2e-test: serving-build
	MLOPS_DOCKER_TESTS=1 $(PYTHON) -B -m pytest tests/integration/test_e2e_workflow.py -v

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
