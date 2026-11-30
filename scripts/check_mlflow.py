"""Check that the MLflow tracking server's API and UI respond (MF-015).

Usage: python scripts/check_mlflow.py [TRACKING_URI]
Defaults to $MLFLOW_TRACKING_URI or http://localhost:5001.
"""

import json
import os
import sys
import urllib.request


def main(argv: list[str]) -> int:
    default = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5001")
    base = (argv[1] if len(argv) > 1 else default).rstrip("/")
    checks = {
        "health": f"{base}/health",
        "ui": f"{base}/",
        "api": f"{base}/api/2.0/mlflow/experiments/search?max_results=1",
    }
    ok = True
    for name, url in checks.items():
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                body = response.read()
                if name == "api":
                    json.loads(body)
                print(f"{name}: OK ({response.status}) {url}")
        except Exception as exc:  # report every failing endpoint, then exit 1
            ok = False
            print(f"{name}: FAILED {url} ({type(exc).__name__})", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
