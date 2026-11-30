# Reusable inference service image (MF-034).
#
# One image serves any compatible registered model. Choose the model at run
# time with environment variables:
#   MLOPS_TRACKING_URI   MLflow server, e.g. http://mlflow:5000
#   MLOPS_MODEL_NAME     registered model name
#   MLOPS_MODEL_VERSION  version to serve, or
#   MLOPS_MODEL_ALIAS    alias to pin at start-up (e.g. champion)
#
# Build: make serving-build
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MPLBACKEND=Agg \
    MLFLOW_DISABLE_AGENT_HINT=1

WORKDIR /opt/mlops
COPY docker/requirements.lock ./requirements.lock
RUN pip install --root-user-action=ignore -r requirements.lock

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --root-user-action=ignore --no-deps .

ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="mlops-serving" \
      org.opencontainers.image.revision="${GIT_SHA}"

RUN useradd --create-home --uid 10001 serving
USER serving
WORKDIR /home/serving

EXPOSE 8080
# Ready means the pinned model is loaded and can predict.
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ready', timeout=2)"]

CMD ["uvicorn", "--factory", "mlops_platform.serving.app:app_from_env", \
     "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
