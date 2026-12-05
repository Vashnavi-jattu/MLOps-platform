"""Run a progressive canary with live traffic (MF-062, MF-065).

Usage:
  python scripts/canary_rollout_check.py CHAMPION_ID CHALLENGER_ID [--fault-error-rate 0.3]
      [--report docs/reports/canary-promotion.md]

Sends ~10 predictions per second through the gateway while
`mlops canary rollout` moves the challenger through 10/25/50/100 percent.

- Without --fault-error-rate the challenger is healthy and should be
  promoted after passing every stage (MF-062).
- With --fault-error-rate the challenger is first patched to fail that share
  of predictions (test-only fault injection). The first stage's error-rate
  gate should fail, the gateway should return to the champion, and the run
  records the failure reason and recovery time (MF-065). The patch is
  removed afterwards.

Writes the run's stages, gate results, and traffic counts to the report.
"""

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from mlops_platform.canary import GATEWAY_URL
from mlops_platform.progressive import VERIFY_INSTANCE, CanaryPolicy, ProgressiveRollout
from mlops_platform.store import PlatformStore


class Traffic:
    def __init__(self) -> None:
        self.versions: Counter[str] = Counter()
        self.statuses: Counter[int] = Counter()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        body = json.dumps({"instances": [VERIFY_INSTANCE]}).encode()
        while not self.stop.is_set():
            request = urllib.request.Request(
                f"{GATEWAY_URL}/predict",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    self.statuses[response.status] += 1
                    self.versions[json.loads(response.read())["model_version"]] += 1
            except urllib.error.HTTPError as error:
                self.statuses[error.code] += 1
            except OSError:
                self.statuses[0] += 1
            time.sleep(0.1)


def kubectl(*args: str) -> None:
    subprocess.run(["kubectl", "--context", "kind-mlops", "-n", "mlops", *args], check=True,
                   capture_output=True, text=True, timeout=300)  # fmt: skip


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("champion")
    parser.add_argument("challenger")
    parser.add_argument("--fault-error-rate", type=float, default=0.0)
    parser.add_argument("--window", type=int, default=30)
    parser.add_argument("--report", default="docs/reports/canary-promotion.md")
    args = parser.parse_args(argv[1:])

    store = PlatformStore()
    challenger = store.get_deployment(args.challenger)
    name = str(challenger.container_name)
    if args.fault_error_rate:
        kubectl(
            "set",
            "env",
            f"deployment/{name}",
            f"MLOPS_FAULT_ERROR_RATE={args.fault_error_rate}",
        )
        kubectl("rollout", "status", f"deployment/{name}", "--timeout=240s")

    traffic = Traffic()
    traffic.thread.start()
    lines: list[str] = []
    try:
        engine = ProgressiveRollout(
            store, log=lambda message: (print(message), lines.append(message))
        )
        run = engine.run(
            args.champion, args.challenger, CanaryPolicy(window_seconds=args.window)
        )
    finally:
        traffic.stop.set()
        traffic.thread.join()
        if args.fault_error_rate:
            kubectl("set", "env", f"deployment/{name}", "MLOPS_FAULT_ERROR_RATE-")

    expected = "rolled_back" if args.fault_error_rate else "promoted"
    passed = run.status == expected
    report = [
        "# Progressive canary run (MF-062, MF-065)",
        "",
        f"Recorded {datetime.now(UTC):%Y-%m-%d %H:%M} UTC on the local kind cluster with "
        "`python scripts/canary_rollout_check.py`"
        + (
            f" `--fault-error-rate {args.fault_error_rate}`"
            if args.fault_error_rate
            else ""
        )
        + ".",
        "",
        f"- Canary run `{run.id}`: champion deployment `{run.champion_deployment}` "
        f"(v{store.get_deployment(run.champion_deployment).model_version}), challenger "
        f"`{run.challenger_deployment}` (v{challenger.model_version}).",
        f"- Policy: stages {'/'.join(str(s) for s in run.policy['stages'])}%, "
        f"{run.policy['window_seconds']} s per stage, at most "
        f"{run.policy['max_error_rate']:.0%} 5xx, P95 at most {run.policy['max_p95_ms']:.0f} ms, "
        f"at least {run.policy['min_requests']} challenger requests.",
        f"- Outcome: **{run.status}** (expected {expected}: {'PASS' if passed else 'FAIL'}).",
    ]
    if run.failure_reason:
        report.append(f"- Failure reason: {run.failure_reason}")
    if run.recovery_seconds is not None:
        report.append(
            f"- Recovery: {run.recovery_seconds} s from detection until 20 consecutive "
            "gateway predictions came from the champion."
        )
    report += [
        f"- Background traffic: {dict(sorted(traffic.statuses.items()))} by HTTP status; "
        f"responses by model version {dict(sorted(traffic.versions.items()))}.",
        "",
        "## Stages",
        "",
        "| Stage | Result | Gates |",
        "| ---: | --- | --- |",
    ]
    for stage in run.stages:
        gates = "; ".join(
            f"{'✓' if c['passed'] else '✗'} {c['gate']}: {c['detail']}"
            for c in stage.checks
        )
        report.append(
            f"| {stage.percent}% | {'pass' if stage.passed else 'fail'} | {gates} |"
        )
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
