// Typed client for the MLOPs control API (/api/v1). The dashboard only talks
// to this API; it never reaches MLflow, the database, or Docker directly.

import { getToken } from "./auth";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1"
).replace(/\/$/, "");

export interface ErrorDetail {
  field?: string;
  message: string;
  name?: string;
  passed?: boolean;
  reason?: string;
}

/** An error returned by the API's JSON error envelope, or a network failure. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly details: ErrorDetail[] = [],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ProjectSummary {
  id: string;
  description: string;
  created_at: string;
  config_path: string;
  experiment_name: string;
  model_name: string;
  dataset: { path: string; target: string };
  models: string[];
  config: Record<string, unknown>;
}

export interface RunSummary {
  run_id: string;
  run_name: string;
  model: string;
  status: string;
  start_time_ms: number;
  random_seed: string;
  metrics: Record<string, number>;
  params: Record<string, string>;
}

export interface RunDetails {
  run_id: string;
  run_name: string;
  status: string;
  start_time: string | null;
  end_time: string | null;
  params: Record<string, string>;
  metrics: Record<string, number>;
  lineage: Record<string, string>;
  artifacts: string[];
}

export interface RegisteredModel {
  name: string;
  latest_version: string | null;
  aliases: Record<string, string>;
  description: string;
}

export interface ModelVersion {
  name: string;
  version: string;
  source_run_id: string;
  artifact_uri: string;
  created_at: string;
  status: string;
  aliases: string[];
  dataset_sha256: string | null;
  git_sha: string | null;
  model_type: string | null;
  metrics: Record<string, number>;
  params: Record<string, string>;
}

export interface Operation {
  id: string;
  kind: string;
  status: "pending" | "running" | "succeeded" | "failed";
  project_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  result: unknown;
  error: string | null;
}

export interface Accepted {
  operation_id: string;
  status: string;
  status_url: string;
}

export interface Deployment {
  id: string;
  model_name: string;
  model_version: string;
  status: "pending" | "starting" | "healthy" | "failed" | "stopped";
  endpoint: string | null;
  container_name: string | null;
  port: number | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface DeploymentEvent {
  status: string;
  message: string | null;
  at: string;
}

export interface ServingMetadata {
  model_name: string;
  model_version: string;
  run_id: string;
  model_uri: string;
  loaded_at: string;
  inputs: { name: string; type: string }[];
}

export interface PredictionResponse {
  predictions: { label: number | string | boolean; probability: number | null }[];
  model_name: string;
  model_version: string;
  run_id: string;
  request_id: string;
}

export interface Release {
  id: string;
  model_name: string;
  model_version: string;
  model_run_id: string;
  environment: "staging" | "production";
  image: string;
  image_digest: string;
  image_ref: string;
  state: "pending_approval" | "approved" | "rejected" | "deployed" | "failed" | "superseded";
  role: "champion" | "challenger";
  requested_by: string;
  requested_at: string;
  notes: string;
  decided_by: string | null;
  decided_at: string | null;
  decision: string | null;
  decision_reason: string | null;
  deployment_id: string | null;
  history: { state: string; actor: string; message: string; at: string }[];
}

export interface ReleaseSlot {
  environment: string;
  model_name: string;
  role: "champion" | "challenger";
  release_id: string;
  model_version: string;
  image_digest: string;
  deployment_id: string;
  registry_alias: string;
  previous_release_id: string | null;
  updated_at: string;
  deployment_status: string;
  alias_version: string | null;
}

export type DriftStatus = "stable" | "warning" | "drift" | "insufficient_data";

export interface FeatureDrift {
  feature: string;
  psi: number | null;
  status: DriftStatus;
  live_samples: number;
  kind: "numeric" | "categorical";
  reference_proportions: number[];
  live_counts: number[];
  unseen: number;
}

export interface DriftCheck {
  id: string;
  deployment_id: string;
  model_name: string;
  model_version: string;
  checked_at: string;
  window_hours: number;
  rows: number;
  status: DriftStatus;
  features: FeatureDrift[];
  reference: {
    run_id: string;
    dataset: { sha256: string; rows: number; split: string } | null;
    created_at: string | null;
    thresholds: { warning_psi: number; drift_psi: number; min_samples: number };
  };
}

export interface DriftHistoryEntry {
  id: string;
  checked_at: string;
  status: DriftStatus;
  rows: number;
  window_hours: number;
  model_version: string;
  flagged: string[];
}

export interface Health {
  status: string;
  service_version: string;
  tracking: { uri: string; status: string };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  const token = getToken();
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init?.headers,
      },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(
      `Cannot reach the MLOPs API at ${API_BASE_URL}. Is 'mlops api' running?`,
      0,
      "network_error",
    );
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body?.error;
    throw new ApiError(
      error?.message ?? `Request failed with status ${response.status}.`,
      response.status,
      error?.code ?? "http_error",
      error?.details ?? [],
    );
  }
  return body as T;
}

const enc = encodeURIComponent;

export const api = {
  health: () => request<Health>("/health"),
  me: () => request<{ name: string; role: "viewer" | "operator" | "admin" }>("/auth/me"),
  projects: () => request<ProjectSummary[]>("/projects"),
  project: (id: string) => request<ProjectSummary>(`/projects/${enc(id)}`),
  createProject: (config: Record<string, unknown>) =>
    request<ProjectSummary>("/projects", {
      method: "POST",
      body: JSON.stringify({ config }),
    }),
  startRun: (projectId: string, seed?: number) =>
    request<Accepted>(`/projects/${enc(projectId)}/runs`, {
      method: "POST",
      body: JSON.stringify(seed === undefined ? {} : { seed }),
    }),
  runs: (projectId: string) =>
    request<RunSummary[]>(`/runs?project_id=${enc(projectId)}&limit=200`),
  run: (runId: string) => request<RunDetails>(`/runs/${enc(runId)}`),
  operation: (id: string) => request<Operation>(`/operations/${enc(id)}`),
  operations: (projectId?: string) =>
    request<Operation[]>(
      projectId ? `/operations?project_id=${enc(projectId)}` : "/operations",
    ),
  models: () => request<RegisteredModel[]>("/models"),
  versions: (name: string) =>
    request<ModelVersion[]>(`/models/${enc(name)}/versions`),
  registerModel: (runId: string, opts: { name?: string; projectId?: string }) =>
    request<ModelVersion>("/models", {
      method: "POST",
      body: JSON.stringify({
        run_id: runId,
        ...(opts.name ? { name: opts.name } : {}),
        ...(opts.projectId ? { project_id: opts.projectId } : {}),
      }),
    }),
  deployments: () => request<Deployment[]>("/deployments"),
  deployment: (id: string) => request<Deployment>(`/deployments/${enc(id)}`),
  deploymentEvents: (id: string) =>
    request<DeploymentEvent[]>(`/deployments/${enc(id)}/events`),
  deploymentMetadata: (id: string) =>
    request<ServingMetadata>(`/deployments/${enc(id)}/metadata`),
  deploy: (modelName: string, modelVersion: string) =>
    request<Accepted & { deployment: Deployment }>("/deployments", {
      method: "POST",
      body: JSON.stringify({ model_name: modelName, model_version: modelVersion }),
    }),
  stopDeployment: (id: string) =>
    request<Deployment>(`/deployments/${enc(id)}`, { method: "DELETE" }),
  predict: (id: string, instances: Record<string, unknown>[]) =>
    request<PredictionResponse>(`/deployments/${enc(id)}/predictions`, {
      method: "POST",
      body: JSON.stringify({ instances }),
    }),
  releases: () => request<Release[]>("/releases"),
  releaseSlots: () => request<ReleaseSlot[]>("/release-slots"),
  requestRelease: (body: {
    model_name: string;
    model_version: string;
    environment: Release["environment"];
    role: Release["role"];
    notes: string;
  }) => request<Release>("/releases", { method: "POST", body: JSON.stringify(body) }),
  decideRelease: (id: string, approve: boolean, reason: string) =>
    request<Release>(`/releases/${enc(id)}/${approve ? "approve" : "reject"}`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  deployRelease: (id: string) =>
    request<Accepted & { release: Release }>(`/releases/${enc(id)}/deploy`, {
      method: "POST",
    }),
  drift: (deploymentId: string) =>
    request<{ latest: DriftCheck | null; history: DriftHistoryEntry[] }>(
      `/deployments/${enc(deploymentId)}/drift`,
    ),
  checkDrift: (deploymentId: string, windowHours: number) =>
    request<DriftCheck>(
      `/deployments/${enc(deploymentId)}/drift/check?window_hours=${windowHours}`,
      { method: "POST" },
    ),
  driftOverview: () =>
    request<(Omit<DriftCheck, "features"> & { flagged: string[] })[]>("/drift"),
  promote: (name: string, version: string, projectId: string) =>
    request<unknown>(
      `/models/${enc(name)}/versions/${enc(version)}/promote`,
      { method: "POST", body: JSON.stringify({ project_id: projectId }) },
    ),
};

/** Poll an operation until it finishes. */
export async function waitForOperation(
  id: string,
  onUpdate?: (op: Operation) => void,
  intervalMs = 1500,
): Promise<Operation> {
  for (;;) {
    const op = await api.operation(id);
    onUpdate?.(op);
    if (op.status === "succeeded" || op.status === "failed") return op;
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}
