"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { ApiError, api, waitForOperation, type Operation } from "@/lib/api";
import { formatDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const STATUS_BADGE: Record<Operation["status"], string> = {
  pending: "badge",
  running: "badge badge-accent",
  succeeded: "badge badge-success",
  failed: "badge badge-danger",
};

export default function ProjectDetailPage() {
  const { id } = useParams<{ id: string }>();
  const project = useApi(() => api.project(id), [id]);
  const operations = useApi(() => api.operations(id), [id]);
  const [training, setTraining] = useState<Operation | null>(null);
  const [trainError, setTrainError] = useState<ApiError | null>(null);

  async function startTraining() {
    setTrainError(null);
    try {
      const accepted = await api.startRun(id);
      const final = await waitForOperation(accepted.operation_id, setTraining);
      setTraining(final);
    } catch (error) {
      setTrainError(
        error instanceof ApiError ? error : new ApiError("Training failed to start.", 0, "client_error"),
      );
    } finally {
      operations.reload();
    }
  }

  if (project.status === "loading") return <LoadingState label="Loading project" />;
  if (project.status === "error") {
    return <ErrorState error={project.error} onRetry={project.reload} />;
  }

  const data = project.data;
  const busy = training?.status === "pending" || training?.status === "running";

  return (
    <>
      <div className="breadcrumb">
        <Link href="/projects">Projects</Link> / {data.id}
      </div>
      <div className="page-header">
        <div>
          <h1>{data.id}</h1>
          <p className="subtitle">{data.description || "No description."}</p>
        </div>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <Link className="button button-secondary" href={`/projects/${data.id}/experiments`}>
            Experiments
          </Link>
          <button type="button" className="button" onClick={startTraining} disabled={busy}>
            {busy ? "Training…" : "Start training"}
          </button>
        </div>
      </div>

      {training ? (
        <div
          className={
            training.status === "succeeded"
              ? "notice notice-success"
              : training.status === "failed"
                ? "notice notice-danger"
                : "notice"
          }
          role="status"
        >
          Training {training.status}
          {training.status === "succeeded" ? (
            <>
              {" — "}
              <Link href={`/projects/${data.id}/experiments`}>compare the new runs</Link>
            </>
          ) : null}
          {training.error ? `: ${training.error}` : null}
        </div>
      ) : null}
      {trainError ? <ErrorState error={trainError} /> : null}

      <div className="grid">
        <section className="card">
          <h2>Configuration</h2>
          <dl className="kv">
            <dt>Dataset</dt>
            <dd className="mono">{data.dataset.path}</dd>
            <dt>Target</dt>
            <dd>{data.dataset.target}</dd>
            <dt>Models</dt>
            <dd>{data.models.join(", ")}</dd>
            <dt>Experiment</dt>
            <dd>{data.experiment_name}</dd>
            <dt>Registry name</dt>
            <dd className="mono">{data.model_name}</dd>
            <dt>Config file</dt>
            <dd className="mono">{data.config_path}</dd>
            <dt>Created</dt>
            <dd>{formatDate(data.created_at)}</dd>
          </dl>
        </section>
        <section className="card">
          <h2>Training settings</h2>
          <dl className="kv">
            {Object.entries(
              (data.config.training ?? {}) as Record<string, unknown>,
            )
              .filter(([key]) => key !== "hyperparameters" && key !== "models")
              .map(([key, value]) => (
                <div key={key} style={{ display: "contents" }}>
                  <dt>{key}</dt>
                  <dd>{String(value)}</dd>
                </div>
              ))}
          </dl>
        </section>
      </div>

      <section className="card">
        <h2>Operations</h2>
        {operations.status === "loading" ? <LoadingState rows={2} /> : null}
        {operations.status === "error" ? (
          <ErrorState error={operations.error} onRetry={operations.reload} />
        ) : null}
        {operations.status === "success" && operations.data.length === 0 ? (
          <EmptyState title="No training runs started from the dashboard yet" />
        ) : null}
        {operations.status === "success" && operations.data.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Kind</th>
                  <th>Status</th>
                  <th>Started</th>
                  <th>Finished</th>
                  <th>Error</th>
                </tr>
              </thead>
              <tbody>
                {operations.data.map((op) => (
                  <tr key={op.id}>
                    <td className="mono">{shortId(op.id)}</td>
                    <td>{op.kind}</td>
                    <td>
                      <span className={STATUS_BADGE[op.status]}>{op.status}</span>
                    </td>
                    <td>{formatDate(op.started_at)}</td>
                    <td>{formatDate(op.finished_at)}</td>
                    <td>{op.error ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </>
  );
}
