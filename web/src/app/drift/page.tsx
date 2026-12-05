"use client";

import Link from "next/link";
import { useState } from "react";

import { DriftBadge, DriftTable } from "@/components/DriftView";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { ApiError, api } from "@/lib/api";
import { formatDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function DriftPage() {
  const deployments = useApi(() => api.deployments(), []);
  const [selected, setSelected] = useState("");
  const [tick, setTick] = useState(0);
  const healthy =
    deployments.status === "success" ? deployments.data.filter((d) => d.status === "healthy") : [];
  const deploymentId = selected || healthy[0]?.id || "";
  const drift = useApi(
    () => (deploymentId ? api.drift(deploymentId) : Promise.resolve(null)),
    [deploymentId, tick],
  );
  const [windowHours, setWindowHours] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function check() {
    setBusy(true);
    setError(null);
    try {
      await api.checkDrift(deploymentId, windowHours);
      setTick((n) => n + 1);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught : new ApiError("Check failed.", 0, "client_error"));
    } finally {
      setBusy(false);
    }
  }

  const latest = drift.status === "success" ? drift.data?.latest : null;
  const history = drift.status === "success" ? (drift.data?.history ?? []) : [];

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Input drift</h1>
          <p className="subtitle">Live inputs compared with each model&apos;s training data.</p>
        </div>
      </div>

      {deployments.status === "loading" ? <LoadingState label="Loading deployments" /> : null}
      {deployments.status === "error" ? (
        <ErrorState error={deployments.error} onRetry={deployments.reload} />
      ) : null}
      {deployments.status === "success" && healthy.length === 0 ? (
        <EmptyState
          title="No healthy deployments"
          action={<Link href="/deployments">Deploy a model version</Link>}
        >
          Drift is measured on inputs a running deployment has received.
        </EmptyState>
      ) : null}

      {healthy.length > 0 ? (
        <section className="card">
          <form
            className="form-row"
            onSubmit={(e) => {
              e.preventDefault();
              void check();
            }}
            aria-label="Run a drift check"
          >
            <label>
              Deployment
              <select value={deploymentId} onChange={(e) => setSelected(e.target.value)}>
                {healthy.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.id} ({d.model_name} v{d.model_version})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Window
              <select value={windowHours} onChange={(e) => setWindowHours(Number(e.target.value))}>
                {[1, 6, 24].map((h) => (
                  <option key={h} value={h}>
                    last {h} h
                  </option>
                ))}
              </select>
            </label>
            <div style={{ alignSelf: "end" }}>
              <button type="submit" className="button" disabled={busy || !deploymentId}>
                {busy ? "Checking…" : "Check now"}
              </button>
            </div>
          </form>
          {error ? <ErrorState error={error} /> : null}
        </section>
      ) : null}

      {drift.status === "error" ? <ErrorState error={drift.error} onRetry={drift.reload} /> : null}
      {deploymentId && drift.status === "success" && !latest ? (
        <EmptyState title="No drift checks yet">Run a check after the deployment has received traffic.</EmptyState>
      ) : null}

      {latest ? (
        <>
          <section className="card">
            <h2>
              Latest check <DriftBadge status={latest.status} />
            </h2>
            <dl className="kv" style={{ marginBottom: "1rem" }}>
              <dt>Checked</dt>
              <dd>
                {formatDate(latest.checked_at)}: {latest.rows} inputs in the last{" "}
                {latest.window_hours} h
              </dd>
              <dt>Model</dt>
              <dd>
                {latest.model_name} v{latest.model_version}
              </dd>
              <dt>Reference period</dt>
              <dd>
                Training split of run <span className="mono">{shortId(latest.reference.run_id, 12)}</span>
                {latest.reference.dataset
                  ? `: ${latest.reference.dataset.rows} rows, dataset ${shortId(latest.reference.dataset.sha256, 12)}`
                  : ""}
                {latest.reference.created_at ? `, saved ${formatDate(latest.reference.created_at)}` : ""}
              </dd>
            </dl>
            <DriftTable check={latest} />
          </section>

          <section className="card table-wrap">
            <h2>Alert history</h2>
            <table>
              <thead>
                <tr>
                  <th>Checked</th>
                  <th>Status</th>
                  <th>Version</th>
                  <th className="num">Inputs</th>
                  <th>Flagged features</th>
                </tr>
              </thead>
              <tbody>
                {history.map((entry) => (
                  <tr key={entry.id}>
                    <td>{formatDate(entry.checked_at)}</td>
                    <td>
                      <DriftBadge status={entry.status} />
                    </td>
                    <td>v{entry.model_version}</td>
                    <td className="num">{entry.rows}</td>
                    <td>{entry.flagged.join(", ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      ) : null}
    </>
  );
}
