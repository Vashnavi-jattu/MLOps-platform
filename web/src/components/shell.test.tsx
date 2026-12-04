import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";

import { isActive, Nav } from "./Nav";
import { EmptyState, ErrorState, LoadingState } from "./states";

vi.mock("next/navigation", () => ({ usePathname: () => "/projects/churn" }));
vi.mock("./AuthPanel", () => ({ AuthPanel: () => null }));

describe("navigation", () => {
  it("marks the section that contains the current page", () => {
    expect(isActive("/projects/churn", "/projects")).toBe(true);
    expect(isActive("/projects/churn", "/")).toBe(false);
    expect(isActive("/", "/")).toBe(true);
  });

  it("highlights the active link and toggles the mobile menu", () => {
    render(<Nav />);
    expect(screen.getByRole("link", { name: "Projects" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const toggle = screen.getByRole("button", { name: "Menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });
});

describe("states", () => {
  it("announces loading", () => {
    render(<LoadingState label="Loading runs" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading runs");
  });

  it("explains empty results", () => {
    render(<EmptyState title="No projects yet">Create one.</EmptyState>);
    expect(screen.getByText("No projects yet")).toBeInTheDocument();
  });

  it("shows API errors with details and retries", () => {
    const retry = vi.fn();
    const error = new ApiError("Invalid project", 422, "validation_error", [
      { field: "project.name", message: "Field required" },
    ]);
    render(<ErrorState error={error} onRetry={retry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Invalid project");
    expect(screen.getByText("project.name")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("names a network failure clearly", () => {
    render(<ErrorState error={new ApiError("down", 0, "network_error")} />);
    expect(screen.getByText("Can't reach the API")).toBeInTheDocument();
  });
});

describe("quality gate errors", () => {
  it("labels each gate check as pass or fail", () => {
    const error = new ApiError("Version 2 failed", 409, "quality_gate_failed", [
      { name: "schema", passed: true, reason: "Signature matches.", message: undefined as unknown as string },
      { name: "min:test_f1", passed: false, reason: "test_f1 too low.", message: undefined as unknown as string },
    ]);
    render(<ErrorState error={error} />);
    expect(screen.getByText("Promotion rejected by quality gates")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Fail: test_f1 too low.");
    expect(screen.getByRole("alert")).toHaveTextContent("Pass: Signature matches.");
  });
});
