// Typed client for the MLOPs control API (/api/v1). The dashboard only talks
// to this API; it never reaches MLflow, the database, or Docker directly.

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

export interface Health {
  status: string;
  service_version: string;
  tracking: { uri: string; status: string };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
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
