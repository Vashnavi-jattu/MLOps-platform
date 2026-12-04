"use client";

import type { ReactNode } from "react";

import type { ApiError } from "@/lib/api";

/** Placeholder blocks shown while data loads. */
export function LoadingState({ label = "Loading…", rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div className="state" role="status" aria-live="polite">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton" aria-hidden="true" />
      ))}
    </div>
  );
}

/** Explains that there is nothing to show yet and what to do next. */
export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="state state-empty">
      <h3>{title}</h3>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  );
}

/** Shows an API error with its message and a retry button. */
export function ErrorState({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  return (
    <div className="state state-error" role="alert">
      <h3>{errorTitle(error)}</h3>
      <p>{error.message}</p>
      {error.status === 401 ? (
        <p className="hint">Use “Sign in with a token” in the navigation.</p>
      ) : null}
      {error.details.length > 0 ? (
        <ul className="error-details">
          {error.details.map((detail, i) => (
            <li key={i}>
              {detail.passed === undefined ? null : (
                <strong>{detail.passed ? "Pass" : "Fail"}: </strong>
              )}
              {detail.field ? <code>{detail.field}</code> : null}{" "}
              {detail.message ?? detail.reason}
            </li>
          ))}
        </ul>
      ) : null}
      {onRetry ? (
        <button type="button" className="button" onClick={onRetry}>
          Try again
        </button>
      ) : null}
    </div>
  );
}

function errorTitle(error: ApiError): string {
  if (error.status === 0) return "Can't reach the API";
  if (error.code === "quality_gate_failed") return "Promotion rejected by quality gates";
  if (error.status === 401) return "Sign in required";
  if (error.status === 403) return "Not allowed for your role";
  if (error.status === 404) return "Not found";
  if (error.status === 422) return "Please fix the highlighted problems";
  return "Something went wrong";
}
