// The API token lives in sessionStorage: it is sent only to the MLOPs API
// and is forgotten when the browser tab closes.

const KEY = "mlops-api-token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.sessionStorage.getItem(KEY);
}

export function setToken(token: string | null): void {
  if (token) window.sessionStorage.setItem(KEY, token.trim());
  else window.sessionStorage.removeItem(KEY);
}
