# MLflow tracking server with PostgreSQL, S3 (SeaweedFS, local), and Azure
# Blob Storage (hosted, MF-073) client libraries.
ARG MLFLOW_VERSION=3.18.0
FROM ghcr.io/mlflow/mlflow:v${MLFLOW_VERSION}

# The upstream image lags Debian security fixes; apply them (MF-077). Newer
# setuptools also replaces vendored libraries with known CVEs.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "psycopg[binary]>=3.1,<4" "boto3>=1.34,<2" \
    "azure-storage-blob>=12.19,<13" "azure-identity>=1.15,<2" "setuptools>=80"

COPY ensure_bucket.py ensure_container.py ensure_database.py /opt/mlops/

# Run as an unprivileged user; the server needs no local write access because
# metadata goes to PostgreSQL and artifacts go to the S3 object store.
RUN useradd --create-home --uid 10001 mlflow
USER mlflow

EXPOSE 5000
