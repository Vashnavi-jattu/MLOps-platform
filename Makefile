# Use the Python interpreter from the active virtual environment.
PYTHON ?= python

.PHONY: install data services-up services-down services-logs services-check services-verify lint format-check typecheck test check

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
