// Thin typed client over the Worker's API. Sessions ride on the HttpOnly
// cookie the login endpoint sets; same-origin fetches carry it by default.
// The client never decides permissions: it renders what the server returns,
// including 401/403 bodies (PRD: no client-only permission logic).

import type {
  AuthModeInfo,
  ChatResponse,
  SessionInfo,
  WirePageContext,
  WireTurn,
} from "./types";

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

export function fetchAuthMode(): Promise<AuthModeInfo> {
  return request<AuthModeInfo>("/api/auth/mode");
}

export function login(userId: string): Promise<SessionInfo> {
  return request<SessionInfo>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user: userId }),
  });
}

// access_logout_url is present only when Cloudflare Access fronts the
// deployed hostname (RC1-717): visiting it ends the edge session, the
// second of the two session layers.
export function logout(): Promise<{ ok: boolean; access_logout_url?: string }> {
  return request<{ ok: boolean; access_logout_url?: string }>(
    "/api/auth/logout",
    { method: "POST" },
  );
}

export function sendChat(
  message: string,
  conversation: WireTurn[],
  pageContext: WirePageContext | null = null,
): Promise<ChatResponse> {
  return request<ChatResponse>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      conversation,
      ...(pageContext ? { page_context: pageContext } : {}),
    }),
  });
}

export function fetchEntity(key: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(
    `/api/entity/${encodeURIComponent(key)}`,
  );
}

// ---------------------------------------------------------------------------
// RC1-710: board, scenarios, proposals, history
// ---------------------------------------------------------------------------

import type {
  ApplyStart,
  BoardData,
  ChangeSet,
  Evaluation,
  HistoryEvent,
  Proposal,
  Scenario,
} from "./types";

export function fetchBoard(): Promise<BoardData> {
  return request<BoardData>("/api/board");
}

export function fetchHistory(params: {
  entity_key?: string;
  limit?: number;
}): Promise<{ events: HistoryEvent[] }> {
  const search = new URLSearchParams();
  if (params.entity_key) search.set("entity_key", params.entity_key);
  if (params.limit) search.set("limit", String(params.limit));
  const qs = search.toString();
  return request<{ events: HistoryEvent[] }>(
    `/api/history${qs ? `?${qs}` : ""}`,
  );
}

export function listScenarios(): Promise<Scenario[]> {
  return request<Scenario[]>("/api/scenarios");
}

export function createScenario(
  name: string,
  changes: ChangeSet,
): Promise<Scenario> {
  return request<Scenario>("/api/scenarios", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, changes }),
  });
}

export function deleteScenario(id: string): Promise<{ deleted: string }> {
  return request<{ deleted: string }>(
    `/api/scenarios/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

export function evaluateWhatIf(changes: ChangeSet): Promise<Evaluation> {
  return request<Evaluation>("/api/whatif", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ changes }),
  });
}

export function evaluateScenario(id: string): Promise<Evaluation> {
  return request<Evaluation>(
    `/api/scenarios/${encodeURIComponent(id)}/evaluate`,
  );
}

export function listProposals(status?: string): Promise<Proposal[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return request<Proposal[]>(`/api/proposals${qs}`);
}

export function fetchProposal(id: string): Promise<Proposal> {
  return request<Proposal>(`/api/proposals/${encodeURIComponent(id)}`);
}

export function createProposal(body: {
  title: string;
  scenario_id?: string;
  changes?: ChangeSet;
}): Promise<Proposal> {
  return request<Proposal>("/api/proposals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function rejectProposal(id: string, note: string): Promise<Proposal> {
  return request<Proposal>(
    `/api/proposals/${encodeURIComponent(id)}/reject`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    },
  );
}

export function applyProposal(id: string): Promise<ApplyStart> {
  return request<ApplyStart>(
    `/api/proposals/${encodeURIComponent(id)}/apply`,
    { method: "POST" },
  );
}
