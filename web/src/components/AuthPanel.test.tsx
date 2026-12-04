import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { getToken } from "@/lib/auth";

import { AuthPanel } from "./AuthPanel";

const reload = vi.fn();

beforeEach(() => {
  window.sessionStorage.clear();
  vi.stubGlobal("location", { ...window.location, reload });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AuthPanel", () => {
  it("stores a pasted token and reloads", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new Error("401"));
    render(<AuthPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Sign in with a token" }));
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "mlops_abc" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(getToken()).toBe("mlops_abc");
    expect(reload).toHaveBeenCalled();
  });

  it("shows the signed-in role and signs out", async () => {
    window.sessionStorage.setItem("mlops-api-token", "mlops_abc");
    vi.spyOn(api, "me").mockResolvedValue({ name: "alice", role: "operator" });
    render(<AuthPanel />);
    expect(await screen.findByText(/Signed in as alice/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(getToken()).toBeNull();
  });

  it("sends the token to the API", async () => {
    window.sessionStorage.setItem("mlops-api-token", "mlops_abc");
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ name: "a", role: "viewer" })));
    vi.stubGlobal("fetch", fetchMock);
    await api.me();
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer mlops_abc");
  });
});
