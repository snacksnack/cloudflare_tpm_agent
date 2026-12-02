// Shapes of the RC1-708 chat API (POST /api/chat) and the auth endpoints.
// The backend is the source of truth; these types mirror src/entry.py.

export type Role = "viewer" | "planner" | "approver";

export interface User {
  id: string;
  name: string;
  role: Role;
}

// Which login path the server has active (RC1-716). The server decides;
// the client only renders the matching screen.
export type AuthMode = "okta" | "demo" | "misconfigured" | "disabled";

export interface AuthModeInfo {
  mode: AuthMode;
  detail: string;
}

export interface SessionInfo {
  user: User;
  demo_mode: boolean;
  auth_mode?: AuthMode;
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
  // Live Workers AI usage includes nested objects (e.g.
  // prompt_tokens_details); the UI renders only primitive entries.
  usage?: Record<string, unknown>;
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

// ---------------------------------------------------------------------------
// RC1-720: the persistent Copilot panel's on-screen context
// ---------------------------------------------------------------------------

/** What the workspace has on screen when a message is sent. `label` is the
 * display line in the panel; only `view` and `entity` go on the wire
 * (`page_context`), where the server treats them as untrusted: the entity
 * is revalidated against the store and used only as the lowest-precedence
 * reference source - conversational references always win. */
export interface PageContext {
  view: "board" | "scenarios" | "proposals";
  label: string;
  entity: string | null;
}

/** The wire shape of `page_context` on POST /api/chat. */
export interface WirePageContext {
  view: string;
  entity: string | null;
}

// ---------------------------------------------------------------------------
// RC1-710: board, scenarios, proposals (shapes mirror src/board.py and
// src/change_control.py; the backend is the source of truth)
// ---------------------------------------------------------------------------

export type Completeness = "complete" | "assumption_dependent" | "incomplete";

export interface StoryForecast {
  start_date: string | null;
  finish_date: string | null;
  completeness: Completeness | null;
  reasons: string[];
  assumptions: string[];
  remaining_minutes: number | null;
  remaining_source: string | null;
  overdue_at_as_of: boolean;
  forecast_beyond_due: boolean;
  on_critical_path: boolean;
  slack_days: number | null;
}

export interface BoardStory {
  key: string;
  title: string;
  status: string;
  assignee_id: string | null;
  assignee_name: string | null;
  priority: string | null;
  labels: string[];
  estimate_days: number | null;
  due_date: string | null;
  sprint_id: string | null;
  blockers: string[];
  dependents: string[];
  unresolved_blockers: string[];
  forecast: StoryForecast;
}

export interface BoardEpic {
  key: string;
  name: string;
  goal: string;
  status: string;
  owner_id: string | null;
  owner_name: string | null;
  target_date: string | null;
  rollup: {
    stories_total: number;
    status_counts: Record<string, number>;
    percent_complete: number;
    unestimated_count: number;
    incomplete_forecasts: number;
  };
  stories: BoardStory[];
}

export interface MilestoneForecast {
  id: string;
  name: string | null;
  epic_keys: string[];
  target_date: string | null;
  story_keys: string[];
  completeness: Completeness;
  reasons: { code: string; story_keys: string[] }[];
  assumptions: string[];
  projected_finish: string | null;
  slip_days: number | null;
  known_work_finish: string | null;
  known_work_is_lower_bound: boolean;
}

export interface BoardData {
  as_of_date: string;
  state_revision: number;
  epics: BoardEpic[];
  milestones: MilestoneForecast[];
  critical_path: { critical_keys: string[]; assumptions: string[]; note: string };
  overcommitment: {
    assignee: string;
    unfinished: { key: string; remaining_minutes: number }[];
    remaining_minutes_total: number;
  }[];
  unknown_work_by_assignee: Record<string, string[]>;
  cycles: string[];
}

export type ChangeKind =
  | "target_date_changes"
  | "finish_delays"
  | "added_effort_minutes"
  | "remaining_overrides";

export interface FinishDelaySpec {
  working_days?: number;
  not_before?: string;
}

export interface ChangeSet {
  target_date_changes?: Record<string, string>;
  finish_delays?: Record<string, FinishDelaySpec>;
  added_effort_minutes?: Record<string, number>;
  remaining_overrides?: Record<string, number>;
}

// One run of the scheduling engine, as returned inside an evaluation. Only
// the fields the UI reads are typed; the payload carries more.
export interface ScheduleRun {
  items: Record<
    string,
    {
      finish_date: string | null;
      start_date: string | null;
      completeness: Completeness;
      reasons: string[];
      assumptions: string[];
    }
  >;
  milestones: Record<string, Omit<MilestoneForecast, "name" | "epic_keys">>;
  critical_path: { critical_keys: string[]; note: string; assumptions: string[] };
}

export interface FieldDiff {
  baseline: unknown;
  scenario: unknown;
}

export interface EvalDiff {
  items: Record<string, Record<string, FieldDiff> & { delta_calendar_days?: number }>;
  milestones: Record<string, Record<string, FieldDiff>>;
  notes: { code: string; key: string; detail: string }[];
}

export interface Evaluation {
  as_of_date: string;
  state_revision: number;
  changes: ChangeSet;
  baseline: ScheduleRun;
  scenario: ScheduleRun;
  diff: EvalDiff;
  scenario_id?: string;
}

export interface Scenario {
  id: string;
  name: string;
  created_by: string;
  created_at: string;
  changes: ChangeSet;
  updated_by?: string | null;
  updated_at?: string | null;
}

export type ProposalStatus =
  | "open"
  | "applying"
  | "applied"
  | "rejected"
  | "stale";

export interface Mutation {
  op: string;
  story_key?: string;
  milestone_id?: string;
  from?: string | null;
  to?: string;
  minutes?: number;
  from_minutes?: number | null;
  to_minutes?: number | null;
  estimate_days_from?: number;
  estimate_days_to?: number;
  remaining_minutes_from?: number | null;
  remaining_minutes_to?: number | null;
}

export interface Proposal {
  id: string;
  scenario_id: string | null;
  title: string;
  status: ProposalStatus;
  created_by: string;
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  changes: ChangeSet;
  impact: {
    as_of_date: string;
    state_revision: number;
    diff: EvalDiff;
    // Present on proposals created since RC1-710.
    critical_path?: { baseline: string[]; scenario: string[] };
  };
  base_revision: number;
  mutations: Mutation[];
  apply_id: string | null;
  applied_at: string | null;
  apply_result: {
    proposal_id: string;
    apply_id: string;
    applied_at: string;
    base_revision: number;
    new_revision: number;
    mutations_applied: number;
  } | null;
}

export interface ApplyStart {
  proposal_id: string;
  apply_id: string;
  status: string;
  resumed: boolean;
  workflow_id?: string;
}

export interface HistoryEvent {
  id: number;
  entity_key: string;
  event_type: string;
  field: string | null;
  old_value: string | null;
  new_value: string | null;
  actor_id: string;
  actor_name: string | null;
  occurred_at: string;
}
