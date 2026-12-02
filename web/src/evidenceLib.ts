// Pure helpers for RC1-721: classify a chat response's evidence into a
// question-shaped view model, and format structured dates for display.
// Kept free of React and the DOM so vitest covers them directly
// (web/src/evidenceLib.test.ts).
//
// Everything here is presentation over the deterministic evidence payload
// (docs/ui-decisions.md "Computation boundary"): nothing recomputes a
// forecast, and the only derived numbers are calendar-day differences
// between two payload dates. The backend narration validator is untouched:
// narrated prose keeps ISO dates; only structured fields rendered by these
// views are formatted.
//
// A builder returns null whenever the evidence does not match the shape it
// expects, record by record and field by field; the panel then falls back
// to the generic fact tree, so an unknown or changed evidence shape is
// shown readably, never hidden or misrendered.

import { milestoneState, MILESTONE_STATE_LABELS, calendarDaysBetween, type MilestoneState } from "./boardLib";
import { describeChangeSet, labelForCode } from "./lib";
import type { ChatResponse, Completeness } from "./types";

// ---------------------------------------------------------------------------
// Date formatting (UI-only; structured fields only)
// ---------------------------------------------------------------------------

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;

/** "2027-01-21" -> "Jan 21" (same year as `asOf`) or "Jan 21, 2027"
 * (different year). Anything that is not an ISO date is returned verbatim -
 * a readable fallback, never a guess. Narrated prose is never passed here:
 * the backend validator requires ISO dates there and stays unchanged. */
export function formatShortDate(iso: string, asOf?: string | null): string {
  const match = ISO_DATE.exec(iso);
  if (!match) return iso;
  const [, year, month, day] = match;
  const monthIndex = Number(month) - 1;
  if (monthIndex < 0 || monthIndex > 11) return iso;
  const base = `${MONTHS[monthIndex]} ${Number(day)}`;
  const asOfYear = asOf ? ISO_DATE.exec(asOf)?.[1] : undefined;
  return asOfYear === year ? base : `${base}, ${year}`;
}

/** "2026-12-01" -> "Dec 1, 2026": the long form used for the as-of anchor,
 * where the year is always stated. */
export function formatLongDate(iso: string): string {
  const match = ISO_DATE.exec(iso);
  if (!match) return iso;
  const [, year, month, day] = match;
  const monthIndex = Number(month) - 1;
  if (monthIndex < 0 || monthIndex > 11) return iso;
  return `${MONTHS[monthIndex]} ${Number(day)}, ${year}`;
}

// ---------------------------------------------------------------------------
// Provenance: the one narrator tag per answer
// ---------------------------------------------------------------------------

export interface ProvenanceTag {
  label: string;
  kind: "computed" | "model" | "refused" | "clarification" | "ungrounded";
}

/** The single provenance/narrator tag an answer carries. Since RC1-726,
 * critical facts are always the deterministic rendering and the model
 * contributes only surrounding explanation, so the model tag reads
 * `computed · AI-explained · <model>` rather than the mockup's
 * `AI-narrated`. Refusals and clarifications are their own states; a
 * non-refused answer without citations is surfaced as ungrounded rather
 * than silently labeled computed. */
export function provenanceTag(
  response: Pick<ChatResponse, "refusal" | "clarification" | "grounded" | "model">,
): ProvenanceTag {
  if (response.refusal) return { label: "refused", kind: "refused" };
  if (response.clarification) {
    return { label: "needs clarification", kind: "clarification" };
  }
  if (!response.grounded) return { label: "not grounded", kind: "ungrounded" };
  if (response.model.narrator === "workers-ai") {
    return {
      label: `computed · AI-explained · ${response.model.model ?? "model"}`,
      kind: "model",
    };
  }
  return { label: "computed", kind: "computed" };
}

// ---------------------------------------------------------------------------
// View models
// ---------------------------------------------------------------------------

export interface DepRef {
  key: string;
  title: string | null;
  status: string | null;
}

export interface StoryFactsView {
  kind: "story_facts";
  storyKey: string;
  title: string | null;
  status: string | null;
  assigneeId: string | null;
  assigneeName: string | null;
  epicKey: string | null;
  estimateDays: number | null;
  dueDate: string | null;
  startedAt: string | null;
  completedAt: string | null;
  /** Present on timeline answers only: payload-computed, never derived. */
  elapsedWorkingDays: number | null;
  forecast: {
    startDate: string | null;
    finishDate: string | null;
    completeness: Completeness | null;
    reasons: string[];
    assumptions: string[];
  } | null;
  directBlockers: DepRef[];
  directDependents: DepRef[];
}

export interface EpicRow {
  key: string;
  name: string | null;
  status: string | null;
  owner: string | null;
  targetDate: string | null;
  percentComplete: number;
  done: number;
  total: number;
  inProgress: number;
  blocked: number;
  unestimated: number;
}

export interface EpicComparisonView {
  kind: "epic_comparison";
  rows: EpicRow[];
}

export interface DepNode {
  key: string;
  title: string | null;
  status: string | null;
  assignee: string | null;
  dueDate: string | null;
  depth: number;
}

export interface DependenciesView {
  kind: "dependencies";
  rootKey: string;
  blockers: { nodes: DepNode[]; unresolved: string[] } | null;
  dependents: { nodes: DepNode[]; unresolved: string[] } | null;
}

export interface BeforeAfterField {
  label: string;
  before: string | null;
  after: string | null;
  /** True for known-work bounds: rendered with `≥` and labeled, never as a
   * full forecast. */
  lowerBound: boolean;
  isDate: boolean;
}

export interface BeforeAfterRow {
  key: string;
  isMilestone: boolean;
  /** The headline date movement, when the diff carries one. */
  primary: BeforeAfterField | null;
  /** Calendar days between the primary field's two payload dates. */
  moveDays: number | null;
  secondary: BeforeAfterField[];
}

export interface BeforeAfterView {
  kind: "before_after";
  changeLines: string[];
  milestoneRows: BeforeAfterRow[];
  storyRows: BeforeAfterRow[];
  notes: { key: string; detail: string; code: string }[];
  absorbed: boolean;
  proposal: {
    id: string;
    title: string | null;
    status: string | null;
    baseRevision: number | null;
  } | null;
}

export interface MilestoneRow {
  id: string;
  state: MilestoneState;
  stateLabel: string;
  targetDate: string | null;
  projectedFinish: string | null;
  slipDays: number | null;
  knownWorkFinish: string | null;
  lowerBound: boolean;
  completeness: Completeness;
  assumptions: string[];
  reasons: { code: string; storyKeys: string[] }[];
}

export interface MilestoneForecastsView {
  kind: "milestone_forecasts";
  rows: MilestoneRow[];
}

export interface CriticalPathView {
  kind: "critical_path";
  keys: string[];
  note: string;
  assumptions: string[];
  slack: { key: string; slackDays: number }[];
  /** Items the engine could not give a duration (completeness incomplete). */
  noDuration: string[];
}

export type EvidenceView =
  | StoryFactsView
  | EpicComparisonView
  | DependenciesView
  | BeforeAfterView
  | MilestoneForecastsView
  | CriticalPathView;

// ---------------------------------------------------------------------------
// Narrow helpers: every field is checked before use, so a shape change in
// the backend payload degrades to the fact-tree fallback, never a crash or
// a wrong value.
// ---------------------------------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function strArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

const COMPLETENESS_VALUES: readonly Completeness[] = [
  "complete",
  "assumption_dependent",
  "incomplete",
];

function asCompleteness(value: unknown): Completeness | null {
  return COMPLETENESS_VALUES.includes(value as Completeness)
    ? (value as Completeness)
    : null;
}

// ---------------------------------------------------------------------------
// Builders, one per question type
// ---------------------------------------------------------------------------

function buildForecastFacts(value: unknown): StoryFactsView["forecast"] {
  if (!isRecord(value)) return null;
  return {
    startDate: str(value.start_date),
    finishDate: str(value.finish_date),
    completeness: asCompleteness(value.completeness),
    reasons: strArray(value.reasons),
    assumptions: strArray(value.assumptions),
  };
}

function depRefs(value: unknown): DepRef[] {
  if (!Array.isArray(value)) return [];
  const refs: DepRef[] = [];
  for (const entry of value) {
    if (!isRecord(entry)) continue;
    const key = str(entry.key);
    if (!key) continue;
    refs.push({ key, title: str(entry.title), status: str(entry.status) });
  }
  return refs;
}

function buildStoryFacts(evidence: Record<string, unknown>): StoryFactsView | null {
  // Three shapes land here: a story entity payload (entity_status), the
  // fuzzy-lookup wrapper {match, entity}, and the timeline payload
  // {story, elapsed_working_days_since_start, forecast}.
  let story: Record<string, unknown> | null = null;
  let elapsed: number | null = null;
  let forecast: StoryFactsView["forecast"] = null;

  if (isRecord(evidence.story)) {
    story = evidence.story;
    elapsed = num(evidence.elapsed_working_days_since_start);
    forecast = buildForecastFacts(evidence.forecast);
  } else if (isRecord(evidence.entity) && evidence.entity.kind === "story") {
    story = evidence.entity;
  } else if (evidence.kind === "story") {
    story = evidence;
  }
  if (story === null) return null;
  const storyKey = str(story.key);
  if (!storyKey) return null;
  return {
    kind: "story_facts",
    storyKey,
    title: str(story.title),
    status: str(story.status),
    assigneeId: str(story.assignee_id),
    assigneeName: str(story.assignee_name),
    epicKey: str(story.epic_key),
    estimateDays: num(story.estimate_days),
    dueDate: str(story.due_date),
    startedAt: str(story.started_at),
    completedAt: str(story.completed_at),
    elapsedWorkingDays: elapsed,
    forecast,
    directBlockers: depRefs(story.direct_blockers),
    directDependents: depRefs(story.direct_dependents),
  };
}

function epicRow(entry: Record<string, unknown>): EpicRow | null {
  const key = str(entry.key);
  const rollup = entry.rollup;
  if (!key || !isRecord(rollup)) return null;
  const counts = isRecord(rollup.status_counts) ? rollup.status_counts : {};
  const total = num(rollup.stories_total);
  const percent = num(rollup.percent_complete);
  if (total === null || percent === null) return null;
  return {
    key,
    name: str(entry.name),
    status: str(entry.status),
    owner: str(entry.owner_name) ?? str(entry.owner) ?? str(entry.owner_id),
    targetDate: str(entry.target_date),
    percentComplete: percent,
    done: num(counts.done) ?? 0,
    total,
    inProgress: num(counts.in_progress) ?? 0,
    blocked: num(counts.blocked) ?? 0,
    unestimated: num(rollup.unestimated_count) ?? 0,
  };
}

function buildEpicComparison(
  evidence: Record<string, unknown>,
): EpicComparisonView | null {
  // program_status carries {epics: [...]}; a single-epic entity_status
  // carries the epic payload itself and renders as a one-row comparison.
  if (Array.isArray(evidence.epics)) {
    const rows: EpicRow[] = [];
    for (const entry of evidence.epics) {
      if (!isRecord(entry)) return null;
      const row = epicRow(entry);
      if (row === null) return null;
      rows.push(row);
    }
    return rows.length > 0 ? { kind: "epic_comparison", rows } : null;
  }
  if (evidence.kind === "epic") {
    const row = epicRow(evidence);
    return row ? { kind: "epic_comparison", rows: [row] } : null;
  }
  const entity = evidence.entity;
  if (isRecord(entity) && entity.kind === "epic") {
    const row = epicRow(entity);
    return row ? { kind: "epic_comparison", rows: [row] } : null;
  }
  return null;
}

function depDirection(
  value: unknown,
): { nodes: DepNode[]; unresolved: string[] } | null {
  if (!isRecord(value)) return null;
  if (!Array.isArray(value.nodes)) return null;
  const nodes: DepNode[] = [];
  for (const entry of value.nodes) {
    if (!isRecord(entry)) return null;
    const key = str(entry.key);
    const depth = num(entry.depth);
    if (!key || depth === null) return null;
    nodes.push({
      key,
      title: str(entry.title),
      status: str(entry.status),
      assignee: str(entry.assignee),
      dueDate: str(entry.due_date),
      depth,
    });
  }
  return { nodes, unresolved: strArray(value.unresolved) };
}

function buildDependencies(
  evidence: Record<string, unknown>,
): DependenciesView | null {
  const rootKey = str(evidence.key);
  if (!rootKey) return null;
  const blockers = depDirection(evidence.blockers);
  const dependents = depDirection(evidence.dependents);
  if (blockers === null && dependents === null) return null;
  return { kind: "dependencies", rootKey, blockers, dependents };
}

const MILESTONE_FIELD_LABELS: Record<string, string> = {
  projected_finish: "projected finish",
  slip_days: "slip vs target (days)",
  known_work_finish: "known-work finish",
  completeness: "forecast completeness",
  target_date: "target date",
};

const ITEM_FIELD_LABELS: Record<string, string> = {
  finish_date: "forecast finish",
  start_date: "forecast start",
  completeness: "forecast completeness",
  overdue_at_as_of: "overdue now",
  forecast_beyond_due: "forecast beyond due date",
  due_date: "due date",
};

function fieldValue(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "string") {
    return /^[a-z_]+$/.test(value) ? labelForCode(value) : value;
  }
  if (typeof value === "number") return String(value);
  return null;
}

/** Order the diff's changed fields into one headline date move plus
 * secondary lines. The headline prefers the full forecast date; a
 * known-work bound only ever headlines as a labeled lower bound. */
function beforeAfterRow(
  key: string,
  isMilestone: boolean,
  changed: Record<string, unknown>,
): BeforeAfterRow | null {
  const labels = isMilestone ? MILESTONE_FIELD_LABELS : ITEM_FIELD_LABELS;
  const primaryField = isMilestone
    ? ["projected_finish", "known_work_finish"].find((f) => isRecord(changed[f]))
    : ["finish_date"].find((f) => isRecord(changed[f]));
  let primary: BeforeAfterField | null = null;
  let moveDays: number | null = null;
  const secondary: BeforeAfterField[] = [];
  let deltaDays: number | null = null;

  for (const [field, change] of Object.entries(changed)) {
    if (field === "delta_calendar_days") {
      deltaDays = num(change);
      continue;
    }
    if (!isRecord(change) || !("baseline" in change) || !("scenario" in change)) {
      return null;
    }
    const entry: BeforeAfterField = {
      label: labels[field] ?? field.replace(/_/g, " "),
      before: fieldValue(change.baseline),
      after: fieldValue(change.scenario),
      lowerBound: field === "known_work_finish",
      isDate: /date|finish/.test(field) && field !== "slip_days",
    };
    if (field === primaryField) {
      primary = entry;
      const before = str(change.baseline);
      const after = str(change.scenario);
      if (before && after && ISO_DATE.test(before) && ISO_DATE.test(after)) {
        moveDays = calendarDaysBetween(before, after);
      }
    } else {
      secondary.push(entry);
    }
  }
  if (!isMilestone && moveDays === null && deltaDays !== null) {
    moveDays = deltaDays;
  }
  return { key, isMilestone, primary, moveDays, secondary };
}

function buildBeforeAfter(
  evidence: Record<string, unknown>,
): BeforeAfterView | null {
  const diff = evidence.diff;
  if (!isRecord(diff) || !isRecord(diff.items) || !isRecord(diff.milestones)) {
    return null;
  }
  const milestoneRows: BeforeAfterRow[] = [];
  for (const [id, changed] of Object.entries(diff.milestones).sort()) {
    if (!isRecord(changed)) return null;
    const row = beforeAfterRow(id, true, changed);
    if (row === null) return null;
    milestoneRows.push(row);
  }
  const storyRows: BeforeAfterRow[] = [];
  for (const [key, changed] of Object.entries(diff.items).sort()) {
    if (!isRecord(changed)) return null;
    const row = beforeAfterRow(key, false, changed);
    if (row === null) return null;
    storyRows.push(row);
  }
  const notes: BeforeAfterView["notes"] = [];
  if (Array.isArray(diff.notes)) {
    for (const note of diff.notes) {
      if (!isRecord(note)) continue;
      const key = str(note.key);
      const detail = str(note.detail);
      if (!key || !detail) continue;
      notes.push({ key, detail, code: str(note.code) ?? "" });
    }
  }
  let proposal: BeforeAfterView["proposal"] = null;
  if (isRecord(evidence.proposal)) {
    const id = str(evidence.proposal.id);
    if (id) {
      proposal = {
        id,
        title: str(evidence.proposal.title),
        status: str(evidence.proposal.status),
        baseRevision: num(evidence.proposal.base_revision),
      };
    }
  }
  return {
    kind: "before_after",
    changeLines: isRecord(evidence.changes)
      ? describeChangeSet(evidence.changes)
      : [],
    milestoneRows,
    storyRows,
    notes,
    absorbed: milestoneRows.length === 0 && storyRows.length === 0,
    proposal,
  };
}

function milestoneReasons(value: unknown): MilestoneRow["reasons"] {
  if (!Array.isArray(value)) return [];
  const reasons: MilestoneRow["reasons"] = [];
  for (const entry of value) {
    if (isRecord(entry) && typeof entry.code === "string") {
      reasons.push({ code: entry.code, storyKeys: strArray(entry.story_keys) });
    } else if (typeof entry === "string") {
      reasons.push({ code: entry, storyKeys: [] });
    }
  }
  return reasons;
}

function buildMilestoneForecasts(
  evidence: Record<string, unknown>,
): MilestoneForecastsView | null {
  if (!isRecord(evidence.milestones)) return null;
  const rows: MilestoneRow[] = [];
  for (const [id, entry] of Object.entries(evidence.milestones).sort()) {
    if (!isRecord(entry)) return null;
    const completeness = asCompleteness(entry.completeness);
    if (completeness === null) return null;
    const shaped = {
      completeness,
      target_date: str(entry.target_date),
      known_work_finish: str(entry.known_work_finish),
      slip_days: num(entry.slip_days),
    };
    rows.push({
      id,
      state: milestoneState(shaped),
      stateLabel: MILESTONE_STATE_LABELS[milestoneState(shaped)],
      targetDate: shaped.target_date,
      projectedFinish: str(entry.projected_finish),
      slipDays: shaped.slip_days,
      knownWorkFinish: shaped.known_work_finish,
      lowerBound: entry.known_work_is_lower_bound === true,
      completeness,
      assumptions: strArray(entry.assumptions),
      reasons: milestoneReasons(entry.reasons),
    });
  }
  return rows.length > 0 ? { kind: "milestone_forecasts", rows } : null;
}

function buildCriticalPath(
  evidence: Record<string, unknown>,
): CriticalPathView | null {
  const cp = evidence.critical_path;
  if (!isRecord(cp) || !Array.isArray(cp.critical_keys)) return null;
  const note = str(cp.note);
  if (note === null) return null;
  const slack: CriticalPathView["slack"] = [];
  const noDuration: string[] = [];
  if (isRecord(cp.items)) {
    for (const entry of Object.values(cp.items)) {
      if (!isRecord(entry)) continue;
      const key = str(entry.key);
      if (!key) continue;
      const slackDays = num(entry.slack_days);
      if (slackDays !== null && slackDays !== 0) {
        slack.push({ key, slackDays });
      }
      if (entry.completeness === "incomplete") noDuration.push(key);
    }
  }
  slack.sort((a, b) => a.key.localeCompare(b.key));
  noDuration.sort();
  return {
    kind: "critical_path",
    keys: strArray(cp.critical_keys),
    note,
    assumptions: strArray(cp.assumptions),
    slack,
    noDuration,
  };
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

/** Build the question-shaped evidence view for a chat response, or null
 * when the intent has no dedicated view or the evidence does not match the
 * expected shape - the caller then renders the generic fact tree. */
export function buildEvidenceView(
  response: Pick<ChatResponse, "intent" | "evidence">,
): EvidenceView | null {
  const evidence = response.evidence;
  if (!isRecord(evidence) || Object.keys(evidence).length === 0) return null;
  try {
    switch (response.intent) {
      case "entity_status":
      case "lookup":
        return buildStoryFacts(evidence) ?? buildEpicComparison(evidence);
      case "timeline":
        return buildStoryFacts(evidence);
      case "program_status":
        return buildEpicComparison(evidence);
      case "dependencies":
        return buildDependencies(evidence);
      case "whatif":
      case "propose":
        return buildBeforeAfter(evidence);
      case "forecast":
        return buildMilestoneForecasts(evidence);
      case "critical_path":
        return buildCriticalPath(evidence);
      default:
        return null;
    }
  } catch {
    return null;
  }
}
