"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { MetricChart } from "@/components/MetricChart";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { api } from "@/lib/api";
import { differingParams } from "@/lib/compare";
import { formatDate, formatMetric, METRICS, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const MAX_COMPARED = 6;

export default function ExperimentsPage() {
  const { id } = useParams<{ id: string }>();
  const runs = useApi(() => api.runs(id), [id]);
  const [chosen, setChosen] = useState<string[] | null>(null);

  if (runs.status === "loading") return <LoadingState label="Loading runs" />;
  if (runs.status === "error") return <ErrorState error={runs.error} onRetry={runs.reload} />;

  const all = runs.data;
  // Until the user picks, compare the best few runs.
  const selectedIds = chosen ?? all.slice(0, 3).map((r) => r.run_id);
  const selected = all.filter((r) => selectedIds.includes(r.run_id));
  const diff = differingParams(selected);

  function toggle(runId: string) {
    const current = chosen ?? selectedIds;
    if (current.includes(runId)) setChosen(current.filter((v) => v !== runId));
    else if (current.length < MAX_COMPARED) setChosen([...current, runId]);
  }

  return (
    <>
      <div className="breadcrumb">
        <Link href="/projects">Projects</Link> / <Link href={`/projects/${id}`}>{id}</Link> /
        experiments
      </div>
      <div className="page-header">
        <div>
          <h1>Experiments</h1>
          <p className="subtitle">Runs ranked by held-out ROC-AUC. Select up to {MAX_COMPARED} to compare.</p>
        </div>
        <button type="button" className="button button-secondary" onClick={runs.reload}>
          Refresh
        </button>
      </div>

      {all.length === 0 ? (
        <EmptyState
          title="No runs yet"
          action={<Link href={`/projects/${id}`}>Start training from the project page</Link>}
        >
          Runs appear here after training finishes.
        </EmptyState>
      ) : (
        <>
          <section className="card">
            <h2>Comparison</h2>
            {selected.length === 0 ? (
              <p className="subtitle">Select runs in the table below to compare them.</p>
            ) : (
              <>
                <MetricChart
                  metrics={METRICS}
                  series={selected.map((run) => ({
                    id: run.run_id,
                    label: `${run.model} ${shortId(run.run_id, 6)}`,
                    values: run.metrics,
                  }))}
                />
                {diff.length > 0 ? (
                  <div className="table-wrap" style={{ marginTop: "1rem" }}>
                    <h3>Parameters that differ</h3>
                    <table>
                      <thead>
                        <tr>
                          <th>Parameter</th>
                          {selected.map((run) => (
                            <th key={run.run_id} className="mono">
                              {shortId(run.run_id, 6)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {diff.map((key) => (
                          <tr key={key}>
                            <td className="mono">{key}</td>
                            {selected.map((run) => (
                              <td key={run.run_id}>{run.params[key] ?? "—"}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="hint">The selected runs share all parameters.</p>
                )}
              </>
            )}
          </section>

          <section className="card table-wrap">
            <h2>All runs ({all.length})</h2>
            <table>
              <thead>
                <tr>
                  <th>
                    <span className="visually-hidden">Compare</span>
                  </th>
                  <th>Run</th>
                  <th>Model</th>
                  <th>Status</th>
                  <th>Seed</th>
                  {METRICS.map((metric) => (
                    <th key={metric} className="num">
                      {metric.replace(/^test_/, "")}
                    </th>
                  ))}
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {all.map((run) => (
                  <tr key={run.run_id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Compare run ${run.run_id}`}
                        checked={selectedIds.includes(run.run_id)}
                        onChange={() => toggle(run.run_id)}
                      />
                    </td>
                    <td className="mono">
                      <Link href={`/projects/${id}/experiments/${run.run_id}`}>
                        {shortId(run.run_id, 12)}
                      </Link>
                    </td>
                    <td>{run.model}</td>
                    <td>
                      <span className={run.status === "FINISHED" ? "badge badge-success" : "badge badge-danger"}>
                        {run.status.toLowerCase()}
                      </span>
                    </td>
                    <td>{run.random_seed}</td>
                    {METRICS.map((metric) => (
                      <td key={metric} className="num">
                        {formatMetric(run.metrics[metric])}
                      </td>
                    ))}
                    <td>{formatDate(run.start_time_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}
    </>
  );
}
