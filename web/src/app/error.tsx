"use client";

// Catches unexpected rendering errors so one broken page does not take down
// the whole dashboard.
export default function RouteError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="state state-error" role="alert">
      <h3>This page failed to load</h3>
      <p>{error.message || "An unexpected error occurred."}</p>
      <button type="button" className="button" onClick={reset}>
        Try again
      </button>
    </div>
  );
}
