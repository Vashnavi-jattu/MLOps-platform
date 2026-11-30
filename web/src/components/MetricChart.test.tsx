import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { differingParams } from "@/lib/compare";
import type { RunSummary } from "@/lib/api";

import { MetricChart } from "./MetricChart";

describe("MetricChart", () => {
  it("draws one bar per run and metric and describes the data", () => {
    const { container } = render(
      <MetricChart
        metrics={["test_roc_auc", "test_f1"]}
        series={[
          { id: "a", label: "forest", values: { test_roc_auc: 0.98, test_f1: 0.86 } },
          { id: "b", label: "logistic", values: { test_roc_auc: 0.92 } },
        ]}
      />,
    );
    expect(container.querySelectorAll("rect")).toHaveLength(3);
    const chart = screen.getByRole("img");
    expect(chart.getAttribute("aria-label")).toContain("forest: test_roc_auc 0.980");
    expect(chart.getAttribute("aria-label")).toContain("test_f1 missing");
    expect(screen.getByText("logistic")).toBeInTheDocument();
  });
});

describe("differingParams", () => {
  const run = (params: Record<string, string>) =>
    ({ run_id: "x", params, metrics: {} }) as unknown as RunSummary;

  it("lists only parameters whose values differ", () => {
    expect(
      differingParams([
        run({ model: "rf", random_seed: "42", "model.max_depth": "8" }),
        run({ model: "rf", random_seed: "42", "model.max_depth": "None" }),
      ]),
    ).toEqual(["model.max_depth"]);
  });
});
