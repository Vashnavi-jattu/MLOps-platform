"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { ApiError, api, waitForOperation, type Release } from "@/lib/api";
import { formatDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const STATE_CLASS: Record<Release["state"], string> = {
  pending_approval: "badge badge-warning",
  approved: "badge badge-accent",
  rejected: "badge badge-danger",
  deployed: "badge badge-success",
  failed: "badge badge-danger",
};

function ReleaseState({ state }: { state: Release["state"] }) {
  return <span className={STATE_CLASS[state]}>{state.replace("_", " ")}</span>;
}

export default function ReleasesPage() {
  const releases = useApi(() => api.releases(), []);
  const models = useApi(() => api.models(), []);
  const me = useApi(() => api.me(), []);
  const [modelName, setModelName] = useState("");
  const versions = useApi(
    () => (modelName ? api.versions(modelName) : Promise.resolve([])),
    [modelName],
  );
  const [version, setVersion] = useState("");
  const [environment, setEnvironment] = useState<Release["environment"]>("production");
  const [notes, setNotes] = useState("");
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const role = me.status === "success" ? me.data.role : undefined;
  const user = me.status === "success" ? me.data.name : undefined;

  async function act(key: string, action: () => Promise<string>) {
    setBusy(key);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
      releases.reload();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught : new ApiError("Request failed.", 0, "client_error"));
    } finally {
      setBusy(null);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!modelName || !version) return;
    void act("request", async () => {
      const release = await api.requestRelease({
        model_name: modelName,
        model_version: version,
        environment,
        notes,
      });
      setNotes("");
      return `Release ${release.id} requested; it needs an admin's approval.`;
    });
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Releases</h1>
          <p className="subtitle">
            Approved, digest-pinned model releases. Admins approve requests from other people.
          </p>
        </div>
      </div>
      {notice ? (
        <div className="notice notice-success" role="status">
          {notice}
        </div>
      ) : null}
      {error ? <ErrorState error={error} /> : null}

      {role === "operator" || role === "admin" ? (
        <section className="card">
          <h2>Request a release</h2>
          <form className="form" style={{ maxWidth: "none" }} onSubmit={submit} aria-label="Request a release">
            <div className="form-row">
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
                <select value={version} onChange={(e) => setVersion(e.target.value)} disabled={!modelName}>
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
              <label>
                Environment
                <select
                  value={environment}
                  onChange={(e) => setEnvironment(e.target.value as Release["environment"])}
                >
                  <option value="production">production</option>
                  <option value="staging">staging</option>
                </select>
              </label>
            </div>
            <label>
              Notes <span className="hint">(optional)</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div>
              <button type="submit" className="button" disabled={busy !== null || !version}>
                Request release
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {releases.status === "loading" ? <LoadingState label="Loading releases" /> : null}
      {releases.status === "error" ? (
        <ErrorState error={releases.error} onRetry={releases.reload} />
      ) : null}
      {releases.status === "success" && releases.data.length === 0 ? (
        <EmptyState title="No releases yet">Request one above to start the approval flow.</EmptyState>
      ) : null}
      {releases.status === "success"
        ? releases.data.map((release) => {
            const canDecide =
              role === "admin" && release.state === "pending_approval" && release.requested_by !== user;
            const canDeploy =
              (role === "operator" || role === "admin") && release.state === "approved";
            return (
              <article key={release.id} className="card">
                <div className="page-header" style={{ marginBottom: "0.75rem" }}>
                  <h2 style={{ margin: 0 }}>
                    {release.model_name} v{release.model_version} → {release.environment}{" "}
                    <ReleaseState state={release.state} />
                  </h2>
                  <span className="mono hint">{release.id}</span>
                </div>
                <dl className="kv">
                  <dt>Image</dt>
                  <dd className="mono">{release.image}</dd>
                  <dt>Digest</dt>
                  <dd className="mono">{release.image_digest}</dd>
                  <dt>Source run</dt>
                  <dd className="mono">{shortId(release.model_run_id, 12)}</dd>
                  <dt>Requested</dt>
                  <dd>
                    {release.requested_by}, {formatDate(release.requested_at)}
                    {release.notes ? ` — ${release.notes}` : ""}
                  </dd>
                  <dt>Decision</dt>
                  <dd>
                    {release.decision
                      ? `${release.decision} by ${release.decided_by}: ${release.decision_reason}`
                      : "Waiting for an admin"}
                  </dd>
                  {release.deployment_id ? (
                    <>
                      <dt>Deployment</dt>
                      <dd>
                        <Link href={`/deployments/${release.deployment_id}`}>{release.deployment_id}</Link>
                      </dd>
                    </>
                  ) : null}
                </dl>
                <details style={{ marginTop: "0.75rem" }}>
                  <summary>History ({release.history.length})</summary>
                  <ol>
                    {release.history.map((event, i) => (
                      <li key={i}>
                        {event.state} by {event.actor}, {formatDate(event.at)} — {event.message}
                      </li>
                    ))}
                  </ol>
                </details>
                {canDecide ? (
                  <div className="form-row" style={{ marginTop: "0.75rem" }}>
                    <label>
                      Reason
                      <input
                        value={reasons[release.id] ?? ""}
                        onChange={(e) => setReasons({ ...reasons, [release.id]: e.target.value })}
                      />
                    </label>
                    <div style={{ alignSelf: "end", display: "flex", gap: "0.5rem" }}>
                      {[true, false].map((approve) => (
                        <button
                          key={String(approve)}
                          type="button"
                          className={approve ? "button" : "button button-secondary"}
                          disabled={busy !== null || !(reasons[release.id] ?? "").trim()}
                          onClick={() =>
                            act(release.id, async () => {
                              const r = await api.decideRelease(release.id, approve, reasons[release.id]);
                              return `Release ${r.id} ${r.state}.`;
                            })
                          }
                        >
                          {approve ? "Approve" : "Reject"}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}
                {canDeploy ? (
                  <button
                    type="button"
                    className="button"
                    style={{ marginTop: "0.75rem" }}
                    disabled={busy !== null}
                    onClick={() =>
                      act(release.id, async () => {
                        const accepted = await api.deployRelease(release.id);
                        const op = await waitForOperation(accepted.operation_id);
                        if (op.status === "failed") throw new ApiError(op.error ?? "Deploy failed.", 500, "deploy_failed");
                        return `Release ${release.id} deployed.`;
                      })
                    }
                  >
                    {busy === release.id ? "Deploying…" : "Deploy release"}
                  </button>
                ) : null}
              </article>
            );
          })
        : null}
    </>
  );
}
