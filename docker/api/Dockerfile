# MLOPs control API image (MF-072, MF-074).
#
# Runs `uvicorn mlops_platform.api.app:app_from_env`. On AKS it manages
# inference deployments through the Kubernetes adapter, so it includes a
# pinned, checksum-verified kubectl that uses the pod's service account.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ARG TARGETARCH=amd64
ARG KUBECTL_VERSION=v1.36.1
ARG KUBECTL_SHA256_amd64=629d3f410e09bf49b64ae7079f7f0bda1191efed311f7d37fdbab0ad5b0ec2b7
ARG KUBECTL_SHA256_arm64=59f7ee8e477fae658447607dc3c8790ac17a1b016c01c622c12070e969e2d4e7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MPLBACKEND=Agg \
    MLFLOW_DISABLE_AGENT_HINT=1

RUN python - <<EOF
import hashlib, os, urllib.request
arch = "${TARGETARCH}"
expected = {"amd64": "${KUBECTL_SHA256_amd64}", "arm64": "${KUBECTL_SHA256_arm64}"}[arch]
url = f"https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/{arch}/kubectl"
data = urllib.request.urlopen(url, timeout=120).read()
if hashlib.sha256(data).hexdigest() != expected:
    raise SystemExit("kubectl checksum mismatch")
with open("/usr/local/bin/kubectl", "wb") as handle:
    handle.write(data)
os.chmod("/usr/local/bin/kubectl", 0o755)
EOF

WORKDIR /opt/mlops
COPY docker/requirements.lock ./requirements.lock
RUN pip install --root-user-action=ignore -r requirements.lock

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --root-user-action=ignore --no-deps .

ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="mlops-api" \
      org.opencontainers.image.revision="${GIT_SHA}"

RUN useradd --create-home --uid 10001 api
USER api
WORKDIR /home/api

EXPOSE 8000
CMD ["uvicorn", "--factory", "mlops_platform.api.app:app_from_env", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
