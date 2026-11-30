# MLflow tracking server with the PostgreSQL and S3 (SeaweedFS) client libraries.
ARG MLFLOW_VERSION=3.18.0
FROM ghcr.io/mlflow/mlflow:v${MLFLOW_VERSION}

RUN pip install --no-cache-dir "psycopg[binary]>=3.1,<4" "boto3>=1.34,<2"

COPY ensure_bucket.py /opt/mlops/ensure_bucket.py

# Run as an unprivileged user; the server needs no local write access because
# metadata goes to PostgreSQL and artifacts go to the S3 object store.
RUN useradd --create-home --uid 10001 mlflow
USER mlflow

EXPOSE 5000
