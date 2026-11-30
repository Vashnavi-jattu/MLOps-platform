"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { MetricChart } from "@/components/MetricChart";
import { ErrorState, LoadingState } from "@/components/states";
import { ApiError, api, type ModelVersion } from "@/lib/api";
import { formatDate, formatMetric } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const SPLITS = ["validation", "test"] as const;
const BASE_METRICS = ["roc_auc", "f1", "precision", "recall"] as const;

export default function RunDetailPage() {
  const { id, runId } = useParams<{ id: string; runId: string }>();
  const run = useApi(() => api.run(runId), [runId]);
  const [registered, setRegistered] = useState<ModelVersion | null>(null);
  const [registerError, setRegisterError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function register() {
    setBusy(true);
    setRegisterError(null);
    try {
      setRegistered(await api.registerModel(runId, { projectId: id }));
    } catch (error) {
      setRegisterError(error instanceof ApiError ? error : new ApiError("Registration failed.", 0, "client_error"));
    } finally {
      setBusy(false);
    }
  }

  if (run.status === "loading") return <LoadingState label="Loading run" />;
  if (run.status === "error") return <ErrorState error={run.error} onRetry={run.reload} />;
  const data = run.data;
  const finished = data.status === "FINISHED";

  return (
    <>
      <div className="breadcrumb">
        <Link href="/projects">Projects</Link> / <Link href={`/projects/${id}`}>{id}</Link> /{" "}
        <Link href={`/projects/${id}/experiments`}>experiments</Link> / run
      </div>
      <div className="page-header">
        <div>
          <h1>{data.run_name}</h1>
          <p className="subtitle mono">{data.run_id}</p>
        </div>
        <button type="button" className="button" onClick={register} disabled={!finished || busy}>
          {busy ? "Registering…" : "Register as model version"}
        </button>
      </div>
      {registered ? (
        <div className="notice notice-success" role="status">
          Registered <Link href={`/models/${registered.name}`}>{registered.name}</Link> version{" "}
          {registered.version}.
        </div>
      ) : null}
      {registerError ? <ErrorState error={registerError} /> : null}

      <section className="card">
        <h2>Held-out metrics</h2>
        <MetricChart
          metrics={BASE_METRICS}
          series={SPLITS.map((split) => ({
            id: split,
            label: split,
            values: Object.fromEntries(
              BASE_METRICS.map((m) => [m, data.metrics[`${split}_${m}`]]),
            ),
          }))}
        />
      </section>

      <div className="grid">
        <section className="card">
          <h2>Run</h2>
          <dl className="kv">
            <dt>Status</dt>
            <dd>{data.status}</dd>
            <dt>Started</dt>
            <dd>{formatDate(data.start_time)}</dd>
            <dt>Ended</dt>
            <dd>{formatDate(data.end_time)}</dd>
            <dt>Duration</dt>
            <dd>{formatMetric(data.metrics.duration_seconds)} s</dd>
          </dl>
        </section>
        <section className="card">
          <h2>Lineage</h2>
          <dl className="kv">
            {Object.entries(data.lineage).map(([key, value]) => (
              <div key={key} style={{ display: "contents" }}>
                <dt>{key}</dt>
                <dd className="mono">{value}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section className="card">
          <h2>Parameters</h2>
          <dl className="kv">
            {Object.entries(data.params).map(([key, value]) => (
              <div key={key} style={{ display: "contents" }}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section className="card">
          <h2>All metrics</h2>
          <dl className="kv">
            {Object.entries(data.metrics).map(([key, value]) => (
              <div key={key} style={{ display: "contents" }}>
                <dt>{key}</dt>
                <dd>{formatMetric(value)}</dd>
              </div>
            ))}
          </dl>
          <h3 style={{ marginTop: "1rem" }}>Artifacts</h3>
          <p className="mono">{data.artifacts.join(", ") || "—"}</p>
        </section>
      </div>
    </>
  );
}
