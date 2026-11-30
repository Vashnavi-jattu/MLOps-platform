"use client";

import Link from "next/link";

import { ErrorState, LoadingState } from "@/components/states";
import { api } from "@/lib/api";
import { useApi } from "@/lib/useApi";

export default function OverviewPage() {
  const state = useApi(
    () => Promise.all([api.health(), api.projects(), api.models()]),
    [],
  );

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Overview</h1>
          <p className="subtitle">Projects, experiments, and registered models.</p>
        </div>
      </div>
      {state.status === "loading" ? <LoadingState /> : null}
      {state.status === "error" ? (
        <ErrorState error={state.error} onRetry={state.reload} />
      ) : null}
      {state.status === "success" ? (
        <div className="grid">
          <div className="card">
            <h3>Projects</h3>
            <div className="stat">{state.data[1].length}</div>
            <Link href="/projects">View projects</Link>
          </div>
          <div className="card">
            <h3>Registered models</h3>
            <div className="stat">{state.data[2].length}</div>
            <Link href="/models">View models</Link>
          </div>
          <div className="card">
            <h3>Tracking server</h3>
            <p>
              <span
                className={
                  state.data[0].tracking.status === "ok"
                    ? "badge badge-success"
                    : "badge badge-danger"
                }
              >
                {state.data[0].tracking.status}
              </span>
            </p>
            <code>{state.data[0].tracking.uri}</code>
          </div>
        </div>
      ) : null}
    </>
  );
}
