// Shapes of the RC1-708 chat API (POST /api/chat) and the auth endpoints.
// The backend is the source of truth; these types mirror src/entry.py.

export type Role = "viewer" | "planner" | "approver";

export interface User {
  id: string;
  name: string;
  role: Role;
}

export interface SessionInfo {
  user: User;
  demo_mode: boolean;
}

export interface ClarificationOption {
  label: string;
  // Exactly one of these accompanies the label today: `key` on
  // which-record-did-you-mean options, `changes` on change-disambiguation
  // and what-if/proposal redirect options.
  key?: string;
  changes?: unknown;
}

export interface Clarification {
  question: string;
  options?: ClarificationOption[];
}

export interface ModelMeta {
  narrator: "deterministic" | "workers-ai";
  model: string | null;
  gateway: string | null;
  // Present on deterministic answers: why no model narration was used.
  note?: string;
  fallback_reason?: string;
  usage?: Record<string, number>;
}

// Opaque to the client: echoed back verbatim on each conversation turn so
// the backend can resolve follow-ups and bind "apply that change" to the
// state revision the change set was evaluated at. Never read or edited here.
export type TurnContext = Record<string, unknown>;

export interface ChatResponse {
  answer: string;
  intent: string;
  grounded: boolean;
  citations: string[];
  evidence: Record<string, unknown>;
  clarification: Clarification | null;
  refusal: { reason: string } | null;
  context: TurnContext;
  as_of_date: string;
  state_revision: number;
  model: ModelMeta;
}

export interface UserTurn {
  role: "user";
  content: string;
}

export interface AssistantTurn {
  role: "assistant";
  content: string;
  response: ChatResponse;
}

export type Turn = UserTurn | AssistantTurn;

// Wire format of a conversation turn (what POST /api/chat expects back).
export interface WireTurn {
  role: "user" | "assistant";
  content: string;
  context?: TurnContext;
}
