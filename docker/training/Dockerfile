# Reproducible training image (MF-028).
#
# - The base image is pinned by digest.
# - Dependencies are pinned in requirements.lock (generated in this base image
#   with `make docker-train-lock`).
# - The MLOPs commit is baked in through the GIT_SHA build argument because
#   the image has no .git folder.
#
# Build: make docker-train-build
# Run:   make docker-train
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534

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
# pip is not needed at run time and vendors old copies of urllib3 and
# msgpack that scanners flag (MF-077), so remove it from the final image.
RUN python -m pip uninstall -y --root-user-action=ignore pip

ARG GIT_SHA=unknown
ARG GIT_DIRTY=unknown
ENV MLOPS_GIT_SHA=${GIT_SHA} \
    MLOPS_GIT_DIRTY=${GIT_DIRTY}
LABEL org.opencontainers.image.title="mlops-trainer" \
      org.opencontainers.image.revision="${GIT_SHA}"

# Train as an unprivileged user. The project folder is mounted read-only;
# artifacts go to MLflow, not the container filesystem.
RUN useradd --create-home --uid 10001 trainer
USER trainer
WORKDIR /project

ENTRYPOINT ["mlops"]
CMD ["train", "--config", "/project/mlops.yaml"]
