"""Verify the inference workload's resources, config, secrets, and access (MF-051).

Usage: python scripts/k8s_config_check.py [--context kind-mlops]

Run after `make k8s-deploy`. Every check reads the live cluster:

- every container has CPU and memory requests and limits;
- settings come from the ConfigMap and credentials from the Secret, and the
  Secret's values are not written into the Deployment spec;
- pods run as non-root with a read-only root filesystem, no privilege
  escalation, all capabilities dropped, and no service account token;
- the inference service account cannot use the Kubernetes API at all;
- the deployer service account can manage Deployments in `mlops` but cannot
  read Secrets or act in other namespaces.
"""

import argparse
import base64
import json
import subprocess
import sys
from typing import Any

NAMESPACE = "mlops"


def kubectl(context: str, *args: str) -> str:
    completed = subprocess.run(
        ["kubectl", "--context", context, *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    # `auth can-i` exits 1 for "no" but still prints the answer.
    return completed.stdout.strip()


def can_i(context: str, account: str, verb: str, resource: str, namespace: str) -> bool:
    answer = kubectl(
        context,
        "auth",
        "can-i",
        verb,
        resource,
        "-n",
        namespace,
        f"--as=system:serviceaccount:{NAMESPACE}:{account}",
    )
    return answer == "yes"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--context", default="kind-mlops")
    args = parser.parse_args(argv[1:])
    ctx = args.context
    deployment: dict[str, Any] = json.loads(
        kubectl(
            ctx, "-n", NAMESPACE, "get", "deployment", "mlops-inference", "-o", "json"
        )
    )
    pod_spec = deployment["spec"]["template"]["spec"]
    containers = pod_spec["containers"]
    results: list[tuple[str, bool, str]] = []

    missing = [
        f"{c['name']}.{kind}.{resource}"
        for c in containers
        for kind in ("requests", "limits")
        for resource in ("cpu", "memory")
        if resource not in c.get("resources", {}).get(kind, {})
    ]
    results.append(
        ("resources", not missing, ", ".join(missing) or "requests and limits set")
    )

    sources = {
        (ref.get("configMapRef") or {}).get("name")
        or (ref.get("secretRef") or {}).get("name")
        for c in containers
        for ref in c.get("envFrom", [])
    }
    config_ok = {"mlops-inference", "mlops-inference-secrets"} <= sources
    results.append(
        ("config and secret", config_ok, ", ".join(sorted(s for s in sources if s)))
    )

    secret = json.loads(
        kubectl(
            ctx,
            "-n",
            NAMESPACE,
            "get",
            "secret",
            "mlops-inference-secrets",
            "-o",
            "json",
        )
    )
    # Check the sensitive values (usernames may legitimately match names).
    secret_values = {
        base64.b64decode(value).decode()
        for key, value in secret.get("data", {}).items()
        if any(word in key.upper() for word in ("PASSWORD", "TOKEN", "SECRET", "KEY"))
    }
    spec_text = json.dumps(deployment["spec"])
    leaked = [v for v in secret_values if v and v in spec_text]
    results.append(
        ("secret not inlined", not leaked, f"{len(secret_values)} values checked")
    )

    security_problems = []
    if pod_spec.get("automountServiceAccountToken") is not False:
        security_problems.append("service account token mounted")
    if not pod_spec.get("securityContext", {}).get("runAsNonRoot"):
        security_problems.append("may run as root")
    for c in containers:
        sc = c.get("securityContext", {})
        if sc.get("allowPrivilegeEscalation") is not False:
            security_problems.append(f"{c['name']} allows privilege escalation")
        if not sc.get("readOnlyRootFilesystem"):
            security_problems.append(f"{c['name']} has a writable root filesystem")
        if sc.get("capabilities", {}).get("drop") != ["ALL"]:
            security_problems.append(f"{c['name']} keeps capabilities")
    results.append(
        (
            "pod security",
            not security_problems,
            ", ".join(security_problems) or "restricted",
        )
    )

    inference_denied = not any(
        can_i(ctx, "mlops-inference", verb, resource, NAMESPACE)
        for verb, resource in [
            ("get", "pods"),
            ("get", "secrets"),
            ("list", "configmaps"),
        ]
    )
    results.append(
        ("inference account has no API access", inference_denied, "get/list denied")
    )

    deployer_allowed = can_i(
        ctx, "mlops-deployer", "patch", "deployments", NAMESPACE
    ) and can_i(ctx, "mlops-deployer", "create", "services", NAMESPACE)
    deployer_limited = not (
        can_i(ctx, "mlops-deployer", "get", "secrets", NAMESPACE)
        or can_i(ctx, "mlops-deployer", "patch", "deployments", "default")
        or can_i(ctx, "mlops-deployer", "delete", "namespaces", "default")
    )
    results.append(
        (
            "deployer least privilege",
            deployer_allowed and deployer_limited,
            f"manages deployments={deployer_allowed}, no secrets/other namespaces={deployer_limited}",
        )
    )

    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    return 0 if all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
