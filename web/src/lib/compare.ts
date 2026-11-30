import type { RunSummary } from "./api";

/** Parameters whose values differ between the selected runs. */
export function differingParams(runs: RunSummary[]): string[] {
  const keys = new Set(runs.flatMap((run) => Object.keys(run.params)));
  return [...keys]
    .filter((key) => new Set(runs.map((run) => run.params[key] ?? "")).size > 1)
    .sort();
}
