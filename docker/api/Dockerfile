# MLOPs control API image (MF-072, MF-074).
#
# Runs `uvicorn mlops_platform.api.app:app_from_env`. On AKS it manages
# inference deployments through the Kubernetes adapter, so it includes a
# pinned, checksum-verified kubectl that uses the pod's service account.
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534

ARG TARGETARCH=amd64
ARG KUBECTL_VERSION=v1.36.8
ARG KUBECTL_SHA256_amd64=ce77dd448bc306a1dee7b5913fa805b2dd1d6039340b8032b17be1b1c0c79f4d
ARG KUBECTL_SHA256_arm64=3ad73beb978d0457a1f5368c79dd8bbc0b2205bce24ed74c7a14c305bb7b7beb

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
# pip is not needed at run time and vendors old copies of urllib3 and
# msgpack that scanners flag (MF-077), so remove it from the final image.
RUN python -m pip uninstall -y --root-user-action=ignore pip

ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="mlops-api" \
      org.opencontainers.image.revision="${GIT_SHA}"

RUN useradd --create-home --uid 10001 api
USER api
WORKDIR /home/api

EXPOSE 8000
CMD ["uvicorn", "--factory", "mlops_platform.api.app:app_from_env", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
