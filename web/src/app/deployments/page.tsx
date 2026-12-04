"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { DeploymentStatus } from "@/components/DeploymentStatus";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function DeploymentsPage() {
  const router = useRouter();
  const deployments = useApi(() => api.deployments(), []);
  const models = useApi(() => api.models(), []);
  const [modelName, setModelName] = useState("");
  const versions = useApi(
    () => (modelName ? api.versions(modelName) : Promise.resolve([])),
    [modelName],
  );
  const [version, setVersion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function deploy(event: FormEvent) {
    event.preventDefault();
    if (!modelName || !version) return;
    setBusy(true);
    setError(null);
    try {
      const accepted = await api.deploy(modelName, version);
      router.push(`/deployments/${accepted.deployment.id}`);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught : new ApiError("Deploy failed.", 0, "client_error"));
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Deployments</h1>
          <p className="subtitle">Inference services for registered model versions.</p>
        </div>
        <button type="button" className="button button-secondary" onClick={deployments.reload}>
          Refresh
        </button>
      </div>

      <section className="card">
        <h2>Deploy a model version</h2>
        <form className="form-row" onSubmit={deploy} aria-label="Deploy a model version">
          <label>
            Model
            <select
              value={modelName}
              onChange={(e) => {
                setModelName(e.target.value);
                setVersion("");
              }}
            >
              <option value="">Choose a model</option>
              {models.status === "success"
                ? models.data.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name}
                    </option>
                  ))
                : null}
            </select>
          </label>
          <label>
            Version
            <select
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              disabled={!modelName || versions.status !== "success"}
            >
              <option value="">Choose a version</option>
              {versions.status === "success"
                ? versions.data.map((v) => (
                    <option key={v.version} value={v.version}>
                      v{v.version}
                      {v.aliases.length ? ` (${v.aliases.join(", ")})` : ""}
                    </option>
                  ))
                : null}
            </select>
          </label>
          <div style={{ alignSelf: "end" }}>
            <button type="submit" className="button" disabled={busy || !version}>
              {busy ? "Starting…" : "Deploy"}
            </button>
          </div>
        </form>
        {error ? <ErrorState error={error} /> : null}
      </section>

      {deployments.status === "loading" ? <LoadingState label="Loading deployments" /> : null}
      {deployments.status === "error" ? (
        <ErrorState error={deployments.error} onRetry={deployments.reload} />
      ) : null}
      {deployments.status === "success" && deployments.data.length === 0 ? (
        <EmptyState title="No deployments yet">Deploy a registered version above.</EmptyState>
      ) : null}
      {deployments.status === "success" && deployments.data.length > 0 ? (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Deployment</th>
                <th>Model</th>
                <th>Status</th>
                <th>Endpoint</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {deployments.data.map((d) => (
                <tr key={d.id}>
                  <td className="mono">
                    <Link href={`/deployments/${d.id}`}>{d.id}</Link>
                  </td>
                  <td>
                    {d.model_name} v{d.model_version}
                  </td>
                  <td>
                    <DeploymentStatus status={d.status} />
                  </td>
                  <td className="mono">{d.endpoint ?? "—"}</td>
                  <td>{formatDate(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
