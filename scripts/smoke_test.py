"""Smoke-test a running inference service (MF-046).

Usage: python scripts/smoke_test.py ENDPOINT [--model NAME] [--version V]

Checks, in order:
1. GET /health answers 200.
2. GET /ready answers 200 within the timeout.
3. GET /metadata reports the expected model name and version, if given.
4. POST /predict returns one prediction per instance with a probability.
5. POST /predict with an invalid instance answers 422 (input validation).

Exits 0 when every check passes and 1 otherwise, printing each result.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SAMPLE = {
    "Call Failure": 8,
    "Complains": 0,
    "Subscription Length": 38,
    "Charge Amount": 0,
    "Seconds of Use": 4370,
    "Frequency of use": 71,
    "Frequency of SMS": 5,
    "Distinct Called Numbers": 17,
    "Age Group": 3,
    "Tariff Plan": 1,
    "Status": 1,
    "Age": 30,
    "Customer Value": 197.64,
}


def call(url: str, payload: Any = None) -> tuple[int, Any]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")
    except (urllib.error.URLError, OSError):
        return 0, None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("endpoint")
    parser.add_argument("--model")
    parser.add_argument("--version")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv[1:])
    base = args.endpoint.rstrip("/")
    results: list[tuple[str, bool, str]] = []

    status, _ = call(f"{base}/health")
    results.append(("health", status == 200, f"HTTP {status}"))

    deadline = time.monotonic() + args.timeout
    status = 0
    while time.monotonic() < deadline:
        status, _ = call(f"{base}/ready")
        if status == 200:
            break
        time.sleep(2)
    results.append(("ready", status == 200, f"HTTP {status}"))

    status, metadata = call(f"{base}/metadata")
    expected = (
        (not args.model or metadata.get("model_name") == args.model)
        and (not args.version or metadata.get("model_version") == args.version)
        if status == 200
        else False
    )
    shown = (
        f"{metadata.get('model_name')} v{metadata.get('model_version')}"
        if status == 200
        else f"HTTP {status}"
    )
    results.append(("metadata", expected, shown))

    status, body = call(f"{base}/predict", {"instances": [SAMPLE, SAMPLE]})
    predictions = body.get("predictions", []) if status == 200 else []
    ok = (
        status == 200
        and len(predictions) == 2
        and all(p.get("probability") is not None for p in predictions)
    )
    results.append(("predict", ok, f"HTTP {status}, {len(predictions)} predictions"))

    status, body = call(f"{base}/predict", {"instances": [dict(SAMPLE, Age="old")]})
    results.append(("predict rejects bad input", status == 422, f"HTTP {status}"))

    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    return 0 if all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
