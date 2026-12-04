"use client";

import { useState, useSyncExternalStore, type FormEvent } from "react";

import { api } from "@/lib/api";
import { getToken, setToken } from "@/lib/auth";
import { useApi } from "@/lib/useApi";

/** Shows who is signed in and lets the user paste or remove an API token. */
export function AuthPanel() {
  const me = useApi(() => api.me(), []);
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");

  function signIn(event: FormEvent) {
    event.preventDefault();
    if (!value.trim()) return;
    setToken(value);
    // Every page reloads its data with the new token.
    window.location.reload();
  }

  function signOut() {
    setToken(null);
    window.location.reload();
  }

  // Read sessionStorage only in the browser, so server and client HTML match.
  const hasToken = useSyncExternalStore(
    () => () => {},
    () => Boolean(getToken()),
    () => false,
  );

  return (
    <div className="auth-panel">
      {me.status === "success" ? (
        <p className="hint">
          {me.data.name === "anonymous" ? "Read-only visitor" : `Signed in as ${me.data.name}`}{" "}
          <span className="badge">{me.data.role}</span>
        </p>
      ) : (
        <p className="hint">{me.status === "loading" ? "Checking access…" : "Not signed in"}</p>
      )}
      {hasToken ? (
        <button type="button" className="link-button" onClick={signOut}>
          Sign out
        </button>
      ) : open ? (
        <form onSubmit={signIn} className="auth-form" aria-label="Sign in with an API token">
          <label>
            API token
            <input
              type="password"
              autoComplete="off"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="mlops_…"
            />
          </label>
          <button type="submit" className="button">
            Sign in
          </button>
          <span className="hint">Create one with: mlops auth create-token NAME --role operator</span>
        </form>
      ) : (
        <button type="button" className="link-button" onClick={() => setOpen(true)}>
          Sign in with a token
        </button>
      )}
    </div>
  );
}
