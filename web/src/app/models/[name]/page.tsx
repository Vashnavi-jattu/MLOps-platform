"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { MetricChart } from "@/components/MetricChart";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { ApiError, api, type ModelVersion } from "@/lib/api";
import { formatDate, formatMetric, METRICS, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

type Notice = { kind: "success" | "danger"; text: string } | null;

export default function ModelDetailPage() {
  const params = useParams<{ name: string }>();
  const name = decodeURIComponent(params.name);
  const versions = useApi(() => api.versions(name), [name]);
  const projects = useApi(() => api.projects(), []);
  const [runId, setRunId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const gateProject =
    projectId ||
    (projects.status === "success"
      ? (projects.data.find((p) => p.model_name === name)?.id ?? projects.data[0]?.id ?? "")
      : "");

  async function act(action: () => Promise<string>) {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      setNotice({ kind: "success", text: await action() });
      versions.reload();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught : new ApiError("Request failed.", 0, "client_error"));
    } finally {
      setBusy(false);
    }
  }

  function register(event: FormEvent) {
    event.preventDefault();
    if (!runId.trim()) return;
    void act(async () => {
      const version = await api.registerModel(runId.trim(), { name });
      setRunId("");
      return `Registered version ${version.version} from run ${shortId(version.source_run_id, 12)}.`;
    });
  }

  function promote(version: ModelVersion) {
    void act(async () => {
      await api.promote(name, version.version, gateProject);
      return `Version ${version.version} passed the quality gates and is now champion.`;
    });
  }

  return (
    <>
      <div className="breadcrumb">
        <Link href="/models">Models</Link> / {name}
      </div>
      <div className="page-header">
        <div>
          <h1>{name}</h1>
          <p className="subtitle">Version history with lineage and held-out metrics.</p>
        </div>
      </div>

      {notice ? (
        <div className={`notice notice-${notice.kind}`} role="status">
          {notice.text}
        </div>
      ) : null}
      {error ? <ErrorState error={error} /> : null}

      <section className="card">
        <h2>Register a run</h2>
        <form className="form-row" onSubmit={register} aria-label="Register a run">
          <label>
            Run ID
            <input
              value={runId}
              onChange={(e) => setRunId(e.target.value)}
              placeholder="32-character MLflow run ID"
              className="mono"
            />
          </label>
          <div style={{ alignSelf: "end" }}>
            <button type="submit" className="button" disabled={busy || !runId.trim()}>
              Register version
            </button>
          </div>
        </form>
      </section>

      {versions.status === "loading" ? <LoadingState label="Loading versions" /> : null}
      {versions.status === "error" ? (
        <ErrorState error={versions.error} onRetry={versions.reload} />
      ) : null}
      {versions.status === "success" && versions.data.length === 0 ? (
        <EmptyState title="No versions yet">Register a finished run above.</EmptyState>
      ) : null}
      {versions.status === "success" && versions.data.length > 0 ? (
        <>
          <section className="card">
            <h2>Metrics by version</h2>
            <MetricChart
              metrics={METRICS}
              series={versions.data.slice(0, 6).map((v) => ({
                id: v.version,
                label: `v${v.version}${v.aliases.length ? ` (${v.aliases.join(", ")})` : ""}`,
                values: v.metrics,
              }))}
            />
          </section>

          <section className="card">
            <div className="page-header" style={{ marginBottom: "0.75rem" }}>
              <h2 style={{ margin: 0 }}>Versions</h2>
              {projects.status === "success" && projects.data.length > 0 ? (
                <label style={{ minWidth: "220px" }}>
                  Quality gates from project
                  <select value={gateProject} onChange={(e) => setProjectId(e.target.value)}>
                    {projects.data.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.id}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
            </div>
            <div className="grid">
              {versions.data.map((v) => (
                <article key={v.version} className="card" style={{ marginBottom: 0 }}>
                  <h3>
                    v{v.version}{" "}
                    {v.aliases.map((alias) => (
                      <span
                        key={alias}
                        className={alias === "champion" ? "badge badge-success" : "badge badge-accent"}
                        style={{ marginLeft: "0.25rem" }}
                      >
                        {alias}
                      </span>
                    ))}
                  </h3>
                  <dl className="kv">
                    <dt>Model</dt>
                    <dd>{v.model_type ?? "—"}</dd>
                    <dt>Created</dt>
                    <dd>{formatDate(v.created_at)}</dd>
                    <dt>Source run</dt>
                    <dd className="mono">{shortId(v.source_run_id, 12)}</dd>
                    <dt>Dataset</dt>
                    <dd className="mono" title={v.dataset_sha256 ?? undefined}>
                      {shortId(v.dataset_sha256, 12)}
                    </dd>
                    <dt>Git SHA</dt>
                    <dd className="mono">{shortId(v.git_sha, 12)}</dd>
                    <dt>ROC-AUC</dt>
                    <dd>{formatMetric(v.metrics.test_roc_auc)}</dd>
                    <dt>F1</dt>
                    <dd>{formatMetric(v.metrics.test_f1)}</dd>
                    <dt>Status</dt>
                    <dd>{v.status}</dd>
                  </dl>
                  {!v.aliases.includes("champion") ? (
                    <button
                      type="button"
                      className="button button-secondary"
                      style={{ marginTop: "0.75rem" }}
                      disabled={busy || !gateProject}
                      onClick={() => promote(v)}
                    >
                      Promote to champion
                    </button>
                  ) : null}
                </article>
              ))}
            </div>
          </section>
        </>
      ) : null}
    </>
  );
}
