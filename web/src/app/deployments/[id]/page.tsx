"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { DeploymentStatus, exampleInstances, parseInstances } from "@/components/DeploymentStatus";
import { ErrorState, LoadingState } from "@/components/states";
import { ApiError, api, type PredictionResponse } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function DeploymentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [tick, setTick] = useState(0);
  const deployment = useApi(() => api.deployment(id), [id, tick]);
  const current = deployment.status === "success" ? deployment.data.status : undefined;
  // Reload history after the status changes, since the refresh records it.
  const events = useApi(() => api.deploymentEvents(id), [id, tick, current]);
  const healthy = current === "healthy";
  const metadata = useApi(
    () => (healthy ? api.deploymentMetadata(id) : Promise.resolve(null)),
    [id, healthy ? 1 : 0],
  );
  const [payload, setPayload] = useState("");
  const [result, setResult] = useState<PredictionResponse | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  const status = current;
  // Poll while the service is starting so the page turns healthy on its own.
  useEffect(() => {
    if (status !== "pending" && status !== "starting") return;
    const timer = setTimeout(() => setTick((n) => n + 1), 2000);
    return () => clearTimeout(timer);
  }, [status, tick]);

  const template = metadata.status === "success" && metadata.data ? exampleInstances(metadata.data.inputs) : "";

  async function run<T>(action: () => Promise<T>, onDone: (value: T) => void) {
    setBusy(true);
    setError(null);
    try {
      onDone(await action());
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught
          : new ApiError(caught instanceof Error ? caught.message : "Request failed.", 400, "invalid_input"),
      );
    } finally {
      setBusy(false);
    }
  }

  if (deployment.status === "loading" && tick === 0) return <LoadingState label="Loading deployment" />;
  if (deployment.status === "error") {
    return <ErrorState error={deployment.error} onRetry={deployment.reload} />;
  }
  if (deployment.status !== "success") return <LoadingState label="Refreshing" />;
  const d = deployment.data;

  return (
    <>
      <div className="breadcrumb">
        <Link href="/deployments">Deployments</Link> / {d.id}
      </div>
      <div className="page-header">
        <div>
          <h1>
            {d.model_name} v{d.model_version} <DeploymentStatus status={d.status} />
          </h1>
          <p className="subtitle mono">{d.endpoint ?? "No endpoint yet"}</p>
        </div>
        {d.status !== "stopped" ? (
          <button
            type="button"
            className="button button-secondary"
            disabled={busy}
            onClick={() => run(() => api.stopDeployment(id), () => setTick((n) => n + 1))}
          >
            Stop deployment
          </button>
        ) : null}
      </div>
      {d.error ? <div className="notice notice-danger">{d.error}</div> : null}
      {error ? <ErrorState error={error} /> : null}

      <div className="grid">
        <section className="card">
          <h2>Service</h2>
          {metadata.status === "success" && metadata.data ? (
            <dl className="kv">
              <dt>Model</dt>
              <dd>
                <Link href={`/models/${encodeURIComponent(metadata.data.model_name)}`}>
                  {metadata.data.model_name}
                </Link>{" "}
                v{metadata.data.model_version}
              </dd>
              <dt>Source run</dt>
              <dd className="mono">{metadata.data.run_id}</dd>
              <dt>Loaded</dt>
              <dd>{formatDate(metadata.data.loaded_at)}</dd>
              <dt>Inputs</dt>
              <dd>{metadata.data.inputs.length} columns</dd>
            </dl>
          ) : (
            <p className="subtitle">Details appear once the deployment is healthy.</p>
          )}
        </section>
        <section className="card">
          <h2>History</h2>
          {events.status === "success" ? (
            <ol style={{ margin: 0, paddingLeft: "1.25rem" }}>
              {events.data.map((event, i) => (
                <li key={i}>
                  <DeploymentStatus status={event.status} /> {formatDate(event.at)}
                  {event.message ? <div className="hint">{event.message}</div> : null}
                </li>
              ))}
            </ol>
          ) : (
            <LoadingState rows={2} />
          )}
        </section>
      </div>

      {healthy ? (
        <section className="card">
          <h2>Try a prediction</h2>
          <form
            className="form"
            style={{ maxWidth: "none" }}
            onSubmit={(e) => {
              e.preventDefault();
              void run(
                async () => api.predict(id, parseInstances(payload || template)),
                setResult,
              );
            }}
          >
            <label>
              Instances (JSON list)
              <textarea
                className="mono"
                rows={10}
                value={payload || template}
                onChange={(e) => setPayload(e.target.value)}
              />
            </label>
            <div>
              <button type="submit" className="button" disabled={busy}>
                {busy ? "Predicting…" : "Predict"}
              </button>
            </div>
          </form>
          {result ? (
            <div className="table-wrap" style={{ marginTop: "1rem" }}>
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Label</th>
                    <th className="num">Probability</th>
                  </tr>
                </thead>
                <tbody>
                  {result.predictions.map((p, i) => (
                    <tr key={i}>
                      <td>{i}</td>
                      <td>{String(p.label)}</td>
                      <td className="num">{p.probability === null ? "—" : p.probability.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="hint mono">request {result.request_id}</p>
            </div>
          ) : null}
        </section>
      ) : null}
    </>
  );
}
