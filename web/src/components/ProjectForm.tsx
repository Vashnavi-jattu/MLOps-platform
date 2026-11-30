"use client";

import { useState, type FormEvent } from "react";

import { ApiError, api, type ProjectSummary } from "@/lib/api";

import { ErrorState } from "./states";

const MODELS = [
  { id: "logistic_regression", label: "Logistic regression" },
  { id: "random_forest", label: "Random forest" },
];

export interface ProjectFormValues {
  name: string;
  description: string;
  datasetPath: string;
  target: string;
  models: string[];
  testSize: number;
  validationSize: number;
  seed: number;
}

export const DEFAULT_VALUES: ProjectFormValues = {
  name: "",
  description: "",
  datasetPath: "",
  target: "Churn",
  models: MODELS.map((m) => m.id),
  testSize: 0.2,
  validationSize: 0.2,
  seed: 42,
};

/** Client-side checks that mirror the API's config schema. */
export function validateProject(values: ProjectFormValues): string[] {
  const problems: string[] = [];
  if (!/^[A-Za-z0-9_-]+$/.test(values.name)) {
    problems.push("Name may contain only letters, numbers, '_' and '-'.");
  }
  if (!values.datasetPath.trim()) problems.push("Dataset path is required.");
  if (!values.target.trim()) problems.push("Target column is required.");
  if (values.models.length === 0) problems.push("Choose at least one model.");
  if (!(values.testSize > 0 && values.testSize < 1)) {
    problems.push("Test size must be between 0 and 1.");
  }
  if (!(values.validationSize >= 0 && values.validationSize < 1)) {
    problems.push("Validation size must be at least 0 and less than 1.");
  }
  if (values.testSize + values.validationSize >= 1) {
    problems.push("Test and validation sizes together must be less than 1.");
  }
  if (!Number.isInteger(values.seed) || values.seed < 0) {
    problems.push("Seed must be a whole number of 0 or more.");
  }
  return problems;
}

/** Build the mlops.yaml document the API validates and stores. */
export function toConfig(values: ProjectFormValues): Record<string, unknown> {
  return {
    schema_version: 1,
    project: {
      name: values.name,
      ...(values.description ? { description: values.description } : {}),
    },
    dataset: { path: values.datasetPath.trim(), target: values.target.trim() },
    training: {
      task: "classification",
      test_size: values.testSize,
      validation_size: values.validationSize,
      random_seed: values.seed,
      models: values.models,
    },
    registry: { model_name: `${values.name}-classifier` },
  };
}

export function ProjectForm({ onCreated }: { onCreated: (project: ProjectSummary) => void }) {
  const [values, setValues] = useState<ProjectFormValues>(DEFAULT_VALUES);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  const [saving, setSaving] = useState(false);

  const set = <K extends keyof ProjectFormValues>(key: K, value: ProjectFormValues[K]) =>
    setValues((current) => ({ ...current, [key]: value }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    const found = validateProject(values);
    setProblems(found);
    setError(null);
    if (found.length > 0) return;
    setSaving(true);
    try {
      const project = await api.createProject(toConfig(values));
      setValues(DEFAULT_VALUES);
      onCreated(project);
    } catch (caught) {
      setError(
        caught instanceof ApiError ? caught : new ApiError("Could not create the project.", 0, "client_error"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="form" onSubmit={submit} noValidate aria-label="Create project">
      <div className="form-row">
        <label>
          Name
          <input
            value={values.name}
            onChange={(e) => set("name", e.target.value)}
            placeholder="churn-baseline"
            required
          />
        </label>
        <label>
          Description <span className="hint">(optional)</span>
          <input value={values.description} onChange={(e) => set("description", e.target.value)} />
        </label>
      </div>
      <div className="form-row">
        <label>
          Dataset CSV path
          <input
            value={values.datasetPath}
            onChange={(e) => set("datasetPath", e.target.value)}
            placeholder="/path/to/iranian_churn.csv"
            required
          />
          <span className="hint">Absolute, or relative to the project folder on the API host.</span>
        </label>
        <label>
          Target column
          <input value={values.target} onChange={(e) => set("target", e.target.value)} required />
        </label>
      </div>
      <fieldset>
        <legend>Models</legend>
        {MODELS.map((model) => (
          <label key={model.id} className="checkbox">
            <input
              type="checkbox"
              checked={values.models.includes(model.id)}
              onChange={(e) =>
                set(
                  "models",
                  e.target.checked
                    ? [...values.models, model.id]
                    : values.models.filter((m) => m !== model.id),
                )
              }
            />
            {model.label}
          </label>
        ))}
      </fieldset>
      <div className="form-row">
        <label>
          Test size
          <input
            type="number"
            step="0.05"
            min="0.05"
            max="0.9"
            value={values.testSize}
            onChange={(e) => set("testSize", Number(e.target.value))}
          />
        </label>
        <label>
          Validation size
          <input
            type="number"
            step="0.05"
            min="0"
            max="0.9"
            value={values.validationSize}
            onChange={(e) => set("validationSize", Number(e.target.value))}
          />
        </label>
        <label>
          Random seed
          <input
            type="number"
            min="0"
            step="1"
            value={values.seed}
            onChange={(e) => set("seed", Number(e.target.value))}
          />
        </label>
      </div>
      {problems.length > 0 ? (
        <div className="notice notice-danger" role="alert">
          <ul className="error-details">
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {error ? <ErrorState error={error} /> : null}
      <div>
        <button type="submit" className="button" disabled={saving}>
          {saving ? "Creating…" : "Create project"}
        </button>
      </div>
    </form>
  );
}
