// Reproducible load test for the inference service (MF-057), run with k6.
//
//   make load-test PROFILE=light            # against http://localhost:8091
//   make load-test PROFILE=ramp TARGET=...  # another endpoint
//
// Each profile sends POST /predict at a fixed arrival rate (requests per
// second, independent of response time) so runs are comparable:
//
//   smoke   2 rps for 30 s                          sanity check
//   light   10 rps for 2 min                        normal traffic
//   medium  40 rps for 2 min                        busy traffic
//   heavy   100 rps for 2 min                       stress
//   peak    80 rps for 2 min                        the ramp's plateau, held
//   ramp    5 -> 80 rps over 3 min, hold 2 min,     autoscaling (MF-058)
//           back to 5 rps over 1 min, then 3 min at 5 rps
//
// k6 records throughput (http_reqs), latency (http_req_duration with
// p50/p90/p95/p99), and errors (http_req_failed). The summary is written to
// loadtest/results/<profile>-<timestamp>.json.

import http from "k6/http";
import { check } from "k6";

const TARGET = (__ENV.TARGET || "http://host.docker.internal:8091").replace(/\/$/, "");
const PROFILE = __ENV.PROFILE || "smoke";

const PROFILES = {
  smoke: [{ duration: "30s", target: 2 }],
  light: [{ duration: "2m", target: 10 }],
  medium: [{ duration: "2m", target: 40 }],
  heavy: [{ duration: "2m", target: 100 }],
  peak: [{ duration: "2m", target: 80 }],
  ramp: [
    { duration: "3m", target: 80 },
    { duration: "2m", target: 80 },
    { duration: "1m", target: 5 },
    { duration: "3m", target: 5 },
  ],
};

if (!PROFILES[PROFILE]) {
  throw new Error(`Unknown PROFILE ${PROFILE}; use ${Object.keys(PROFILES).join(", ")}`);
}

const constant = PROFILE !== "ramp";
const stages = PROFILES[PROFILE];

export const options = {
  scenarios: {
    predict: constant
      ? {
          executor: "constant-arrival-rate",
          rate: stages[0].target,
          timeUnit: "1s",
          duration: stages[0].duration,
          preAllocatedVUs: 20,
          maxVUs: 200,
        }
      : {
          executor: "ramping-arrival-rate",
          startRate: 5,
          timeUnit: "1s",
          stages,
          preAllocatedVUs: 20,
          maxVUs: 200,
        },
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  thresholds: {
    // The run fails if more than 1% of requests fail or P95 exceeds 500 ms.
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<500"],
  },
};

// Realistic rows from the Iranian Churn schema; one is picked per request.
const ROWS = [
  { "Call Failure": 8, Complains: 0, "Subscription Length": 38, "Charge Amount": 0, "Seconds of Use": 4370, "Frequency of use": 71, "Frequency of SMS": 5, "Distinct Called Numbers": 17, "Age Group": 3, "Tariff Plan": 1, Status: 1, Age: 30, "Customer Value": 197.64 },
  { "Call Failure": 0, Complains: 0, "Subscription Length": 39, "Charge Amount": 0, "Seconds of Use": 318, "Frequency of use": 5, "Frequency of SMS": 7, "Distinct Called Numbers": 4, "Age Group": 2, "Tariff Plan": 1, Status: 2, Age: 25, "Customer Value": 46.035 },
  { "Call Failure": 10, Complains: 1, "Subscription Length": 37, "Charge Amount": 0, "Seconds of Use": 2453, "Frequency of use": 60, "Frequency of SMS": 359, "Distinct Called Numbers": 24, "Age Group": 3, "Tariff Plan": 1, Status: 1, Age: 30, "Customer Value": 1536.52 },
  { "Call Failure": 3, Complains: 0, "Subscription Length": 32, "Charge Amount": 1, "Seconds of Use": 7795, "Frequency of use": 114, "Frequency of SMS": 1, "Distinct Called Numbers": 49, "Age Group": 2, "Tariff Plan": 1, Status: 1, Age: 25, "Customer Value": 314.94 },
];

const PARAMS = { headers: { "Content-Type": "application/json" }, timeout: "10s" };

export default function () {
  const row = ROWS[Math.floor(Math.random() * ROWS.length)];
  const response = http.post(`${TARGET}/predict`, JSON.stringify({ instances: [row] }), PARAMS);
  check(response, {
    "status is 200": (r) => r.status === 200,
    "has a prediction": (r) => r.status === 200 && r.json("predictions.0.label") !== undefined,
  });
}

export function handleSummary(data) {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  const m = data.metrics;
  const d = m.http_req_duration.values;
  const line =
    `profile=${PROFILE} requests=${m.http_reqs.values.count} ` +
    `rps=${m.http_reqs.values.rate.toFixed(1)} ` +
    `failed=${(m.http_req_failed.values.rate * 100).toFixed(2)}% ` +
    `p50=${d.med.toFixed(1)}ms p95=${d["p(95)"].toFixed(1)}ms p99=${d["p(99)"].toFixed(1)}ms`;
  return {
    stdout: `\n${line}\n`,
    [`/results/${PROFILE}-${stamp}.json`]: JSON.stringify(
      { profile: PROFILE, target: TARGET, summary: line, metrics: m },
      null,
      2,
    ),
  };
}
