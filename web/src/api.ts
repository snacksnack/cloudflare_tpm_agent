// Thin typed client over the Worker's API. Sessions ride on the HttpOnly
// cookie the login endpoint sets; same-origin fetches carry it by default.
// The client never decides permissions: it renders what the server returns,
// including 401/403 bodies (PRD: no client-only permission logic).

import type { ChatResponse, SessionInfo, WireTurn } from "./types";

export class ApiError extends Error {
  status: number;
  code: string | undefined;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "The API is unreachable. Is the dev server running?");
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // Non-JSON body (e.g. a gateway error page); fall through to status.
  }
  if (!response.ok) {
    const record = (body ?? {}) as Record<string, unknown>;
    const message =
      typeof record.error === "string"
        ? record.error
        : `request failed (HTTP ${response.status})`;
    const code = typeof record.code === "string" ? record.code : undefined;
    throw new ApiError(response.status, message, code);
  }
  return body as T;
}

export function fetchSession(): Promise<SessionInfo> {
  return request<SessionInfo>("/api/auth/me");
}

export function login(userId: string): Promise<SessionInfo> {
  return request<SessionInfo>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user: userId }),
  });
}

export function logout(): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
}

export function sendChat(
  message: string,
  conversation: WireTurn[],
): Promise<ChatResponse> {
  return request<ChatResponse>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, conversation }),
  });
}

export function fetchEntity(key: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(
    `/api/entity/${encodeURIComponent(key)}`,
  );
}
