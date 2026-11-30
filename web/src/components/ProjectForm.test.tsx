import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_VALUES, ProjectForm, toConfig, validateProject } from "./ProjectForm";

afterEach(() => vi.unstubAllGlobals());

describe("project validation", () => {
  it("accepts valid values and builds the API config", () => {
    const values = { ...DEFAULT_VALUES, name: "churn", datasetPath: "/data/c.csv" };
    expect(validateProject(values)).toEqual([]);
    expect(toConfig(values)).toMatchObject({
      schema_version: 1,
      project: { name: "churn" },
      dataset: { path: "/data/c.csv", target: "Churn" },
      training: { test_size: 0.2, validation_size: 0.2, random_seed: 42 },
      registry: { model_name: "churn-classifier" },
    });
  });

  it("reports every problem", () => {
    const problems = validateProject({
      ...DEFAULT_VALUES,
      name: "bad name",
      models: [],
      testSize: 0.6,
      validationSize: 0.5,
    });
    expect(problems).toHaveLength(4);
  });
});

describe("ProjectForm", () => {
  it("posts the config to the API and reports the created project", async () => {
    const created = { id: "churn" };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(created), { status: 201 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onCreated = vi.fn();
    render(<ProjectForm onCreated={onCreated} />);

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "churn" } });
    fireEvent.change(screen.getByLabelText(/Dataset CSV path/), {
      target: { value: "/data/churn.csv" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/projects$/);
    expect(JSON.parse(init.body).config.project.name).toBe("churn");
  });

  it("shows API validation errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: { code: "invalid_configuration", message: "Dataset is wrong", request_id: "r" },
          }),
          { status: 422 },
        ),
      ),
    );
    render(<ProjectForm onCreated={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "churn" } });
    fireEvent.change(screen.getByLabelText(/Dataset CSV path/), { target: { value: "x.csv" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByText("Dataset is wrong")).toBeInTheDocument();
  });

  it("blocks invalid input before calling the API", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<ProjectForm onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Dataset path is required.");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
