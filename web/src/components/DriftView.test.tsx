import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { DriftCheck } from "@/lib/api";

import { DriftTable } from "./DriftView";

const check: DriftCheck = {
  id: "c1",
  deployment_id: "d1",
  model_name: "churn",
  model_version: "3",
  checked_at: "2026-12-05T10:00:00Z",
  window_hours: 1,
  rows: 600,
  status: "drift",
  reference: {
    run_id: "r1",
    dataset: { sha256: "abc", rows: 1890, split: "train" },
    created_at: null,
    thresholds: { warning_psi: 0.1, drift_psi: 0.25, min_samples: 100 },
  },
  features: [
    { feature: "Age", psi: 0.02, status: "stable", live_samples: 600, kind: "numeric", reference_proportions: [0.5, 0.5], live_counts: [300, 300], unseen: 0 },
    { feature: "Complains", psi: 10.67, status: "drift", live_samples: 600, kind: "categorical", reference_proportions: [0.9, 0.1], live_counts: [0, 600], unseen: 2 },
  ],
};

describe("DriftTable", () => {
  it("sorts features by PSI and shows statuses and thresholds", () => {
    render(<DriftTable check={check} />);
    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Complains");
    expect(rows[1]).toHaveTextContent("10.670");
    expect(rows[1]).toHaveTextContent("drift");
    expect(rows[1]).toHaveTextContent("+2 unseen");
    expect(rows[2]).toHaveTextContent("stable");
    expect(screen.getByText(/below 0.1 stable/)).toBeInTheDocument();
    expect(screen.getAllByRole("img")[0]).toHaveAttribute(
      "aria-label",
      expect.stringContaining("bin 1: 10% vs 100%"),
    );
  });
});
