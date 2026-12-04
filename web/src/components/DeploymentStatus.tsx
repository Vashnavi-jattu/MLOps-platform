import type { Deployment } from "@/lib/api";

const CLASSES: Record<Deployment["status"], string> = {
  pending: "badge",
  starting: "badge badge-warning",
  healthy: "badge badge-success",
  failed: "badge badge-danger",
  stopped: "badge",
};

export function DeploymentStatus({ status }: { status: Deployment["status"] | string }) {
  return (
    <span className={CLASSES[status as Deployment["status"]] ?? "badge"}>{status}</span>
  );
}

/** A starter prediction payload: one instance with every input set to 0. */
export function exampleInstances(inputs: { name: string; type: string }[]): string {
  const instance = Object.fromEntries(
    inputs.map((input) => [input.name, input.type === "string" ? "" : 0]),
  );
  return JSON.stringify([instance], null, 2);
}

/** Parse the predict box: a list of instances or {"instances": [...]}. */
export function parseInstances(text: string): Record<string, unknown>[] {
  const value: unknown = JSON.parse(text);
  const list = Array.isArray(value)
    ? value
    : (value as { instances?: unknown } | null)?.instances;
  if (!Array.isArray(list) || list.length === 0) {
    throw new Error("Enter a non-empty JSON list of instances.");
  }
  if (!list.every((item) => item !== null && typeof item === "object" && !Array.isArray(item))) {
    throw new Error("Each instance must be a JSON object.");
  }
  return list as Record<string, unknown>[];
}
