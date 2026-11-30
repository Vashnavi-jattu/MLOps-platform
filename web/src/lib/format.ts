/** Show an ISO timestamp or epoch milliseconds in the viewer's locale. */
export function formatDate(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? String(value)
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** Metric values with four decimals, or a dash when missing. */
export function formatMetric(value: number | undefined | null): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(4) : "—";
}

export function shortId(id: string | null | undefined, length = 8): string {
  return id ? id.slice(0, length) : "—";
}

/** Metric names the training service logs, in display order. */
export const METRICS = ["test_roc_auc", "test_f1", "test_precision", "test_recall"] as const;
