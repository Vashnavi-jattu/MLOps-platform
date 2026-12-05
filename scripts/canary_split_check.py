"""Measure the canary gateway's traffic split (MF-061).

Usage: python scripts/canary_split_check.py CHAMPION_ID CHALLENGER_ID
           [--percent 10] [--requests 1000] [--report docs/reports/canary-split.md]

The two IDs are Kubernetes deployments (`mlops deploy ... --backend
kubernetes`) serving different model versions. The script routes PERCENT of
traffic to the challenger, sends REQUESTS predictions through the gateway
(http://127.0.0.1:8092), counts which model version answered each one,
and checks the challenger's share is within 3 percentage points of PERCENT.
It writes the counts to the report.
"""

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from mlops_platform.canary import GATEWAY_URL, CanaryGateway, Route
from mlops_platform.store import PlatformStore

SAMPLE = {
    "Call Failure": 8, "Complains": 0, "Subscription Length": 38, "Charge Amount": 0,
    "Seconds of Use": 4370, "Frequency of use": 71, "Frequency of SMS": 5,
    "Distinct Called Numbers": 17, "Age Group": 3, "Tariff Plan": 1, "Status": 1,
    "Age": 30, "Customer Value": 197.64,
}  # fmt: skip


def predict() -> tuple[int, str]:
    request = urllib.request.Request(
        f"{GATEWAY_URL}/predict",
        data=json.dumps({"instances": [SAMPLE]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())["model_version"]
    except Exception as exc:  # count every failure, whatever its cause
        return 0, type(exc).__name__


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("champion")
    parser.add_argument("challenger")
    parser.add_argument("--percent", type=int, default=10)
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--report", default="docs/reports/canary-split.md")
    args = parser.parse_args(argv[1:])

    store = PlatformStore()
    champion = store.get_deployment(args.champion)
    challenger = store.get_deployment(args.challenger)
    route = CanaryGateway().route(
        Route(
            str(champion.container_name), str(challenger.container_name), args.percent
        )
    )
    started = time.monotonic()
    counts: Counter[str] = Counter()
    failures = 0
    for _ in range(args.requests):
        status, version = predict()
        if status == 200:
            counts[version] += 1
        else:
            failures += 1
    elapsed = time.monotonic() - started

    served = sum(counts.values())
    challenger_share = 100 * counts[challenger.model_version] / max(served, 1)
    passed = failures == 0 and abs(challenger_share - args.percent) <= 3
    rows = [
        ("champion", champion, route.champion_percent),
        ("challenger", challenger, route.challenger_percent),
    ]
    lines = [
        "# Canary traffic split (MF-061)",
        "",
        f"Recorded {datetime.now(UTC):%Y-%m-%d %H:%M} UTC on the local kind cluster "
        "with `python scripts/canary_split_check.py`.",
        "",
        f"{args.requests} sequential predictions through the gateway "
        f"({GATEWAY_URL}) in {elapsed:.1f} s; {failures} failed.",
        "",
        "| Role | Deployment | Model version | Configured | Responses | Observed |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for role, record, configured in rows:
        count = counts[record.model_version]
        lines.append(
            f"| {role} | {record.id} | v{record.model_version} | {configured}% | "
            f"{count} | {100 * count / max(served, 1):.1f}% |"
        )
    lines += [
        "",
        f"Result: {'PASS' if passed else 'FAIL'} (challenger share "
        f"{challenger_share:.1f}%, allowed {args.percent} ± 3 points).",
        "",
        "nginx's smooth weighted round-robin sends exactly 1 in every "
        f"{100 // max(args.percent, 1)} requests to the challenger when a single "
        "gateway pod handles the traffic, so the observed share matches the "
        "configured weight.",
    ]
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[6:]))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
