"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError } from "./api";

export type ApiState<T> =
  | { status: "loading"; data?: undefined; error?: undefined }
  | { status: "success"; data: T; error?: undefined }
  | { status: "error"; data?: undefined; error: ApiError };

type Settled<T> =
  | { key: string; status: "success"; data: T }
  | { key: string; status: "error"; error: ApiError };

/**
 * Load data from the API with loading/error states and a reload function.
 * The loader runs again whenever `deps` (strings or numbers) change.
 */
export function useApi<T>(
  loader: () => Promise<T>,
  deps: readonly (string | number | undefined)[],
): ApiState<T> & { reload: () => void } {
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const key = JSON.stringify([...deps, attempt]);

  useEffect(() => {
    let cancelled = false;
    loader().then(
      (data) => {
        if (!cancelled) setSettled({ key, status: "success", data });
      },
      (error: unknown) => {
        if (cancelled) return;
        const apiError =
          error instanceof ApiError
            ? error
            : new ApiError("Something went wrong.", 0, "client_error");
        setSettled({ key, status: "error", error: apiError });
      },
    );
    return () => {
      cancelled = true;
    };
    // `key` captures every dependency, including reloads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  // Results from older dependencies count as still loading.
  if (!settled || settled.key !== key) return { status: "loading", reload };
  if (settled.status === "error") return { status: "error", error: settled.error, reload };
  return { status: "success", data: settled.data, reload };
}
