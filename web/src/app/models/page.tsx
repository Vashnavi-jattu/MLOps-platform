"use client";

import Link from "next/link";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { api } from "@/lib/api";
import { useApi } from "@/lib/useApi";

export default function ModelsPage() {
  const models = useApi(() => api.models(), []);

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Models</h1>
          <p className="subtitle">Registered models in the MLflow Model Registry.</p>
        </div>
      </div>
      {models.status === "loading" ? <LoadingState label="Loading models" /> : null}
      {models.status === "error" ? (
        <ErrorState error={models.error} onRetry={models.reload} />
      ) : null}
      {models.status === "success" && models.data.length === 0 ? (
        <EmptyState
          title="No registered models yet"
          action={<Link href="/projects">Open a project to train and register a run</Link>}
        >
          Register a finished run from its run page to create the first version.
        </EmptyState>
      ) : null}
      {models.status === "success" && models.data.length > 0 ? (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Model</th>
                <th>Latest version</th>
                <th>Aliases</th>
              </tr>
            </thead>
            <tbody>
              {models.data.map((model) => (
                <tr key={model.name}>
                  <td>
                    <Link href={`/models/${encodeURIComponent(model.name)}`}>{model.name}</Link>
                  </td>
                  <td>{model.latest_version ? `v${model.latest_version}` : "—"}</td>
                  <td>
                    {Object.keys(model.aliases).length === 0
                      ? "—"
                      : Object.entries(model.aliases).map(([alias, version]) => (
                          <span
                            key={alias}
                            className={alias === "champion" ? "badge badge-success" : "badge badge-accent"}
                            style={{ marginRight: "0.35rem" }}
                          >
                            {alias} → v{version}
                          </span>
                        ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
