// Pure helpers for the guided scenario/proposal workflow (RC1-719), kept
// free of React and the DOM so vitest covers them directly
// (web/src/scenarioLib.test.ts).
//
// Everything here is presentation over the deterministic engine payload:
// the evaluation's baseline/scenario runs and diff are rendered, never
// recomputed. The role-gate helpers mirror the server's matrix
// (src/change_control.py REQUIRED_ROLES) so disabled actions can explain
// themselves; the server stays authoritative and re-checks every request.

import { labelForCode } from "./lib";
import { milestoneState, scaleFromDates, type TimelineScale } from "./boardLib";
import type { Evaluation, FieldDiff, Role, ScheduleRun } from "./types";

// ---------------------------------------------------------------------------
// Role gates: explain a disabled action, never authorize an allowed one
// ---------------------------------------------------------------------------

/** Mirror of the server's role ranking (src/auth.py ROLE_RANK). */
export const ROLE_RANK: Record<Role, number> = {
  viewer: 0,
  planner: 1,
  approver: 2,
};

/** True when `role` is at or above `required` - the same rule the server
 * applies. Used only to disable buttons with an explanation; the server
 * enforces the matrix on every request regardless. */
export function roleAllows(role: Role, required: Role): boolean {
  return ROLE_RANK[role] >= ROLE_RANK[required];
}

/** Why an action is disabled for this session. Rendered next to the
 * disabled control so the gate is explained, not silent. */
export function roleGateReason(required: Role, role: Role): string {
  return (
    `Needs the ${required} role - you are signed in as a ${role}. ` +
    "The server enforces the same rule on every request."
  );
}

// ---------------------------------------------------------------------------
// Assumptions behind the evaluated dates (rendered above the impact)
// ---------------------------------------------------------------------------

export interface AssumptionLine {
  code: string;
  label: string;
  /** Story keys / milestone ids the code applies to; empty when the engine
   * attached it to the critical path as a whole. */
  keys: string[];
}

/** Aggregate the scenario run's assumption codes - per item, per milestone,
 * and on the critical path - into one line per code, keys sorted. These are
 * the engine's own codes verbatim (labelForCode falls back to the raw code),
 * shown before any impact so the dates are read with their caveats. */
export function evaluationAssumptions(run: ScheduleRun): AssumptionLine[] {
  const byCode = new Map<string, Set<string>>();
  const add = (code: string, key?: string) => {
    const keys = byCode.get(code) ?? new Set<string>();
    if (key) keys.add(key);
    byCode.set(code, keys);
  };
  for (const [key, item] of Object.entries(run.items)) {
    for (const code of item.assumptions) add(code, key);
  }
  for (const [id, milestone] of Object.entries(run.milestones)) {
    for (const code of milestone.assumptions) add(code, id);
  }
  for (const code of run.critical_path.assumptions) add(code);
  return [...byCode.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([code, keys]) => ({
      code,
      label: labelForCode(code),
      keys: [...keys].sort(),
    }));
}

/** Milestones whose scenario forecast is incomplete: their dates are lower
 * bounds, and the assumptions box says so before the bars are read. */
export function incompleteMilestones(run: ScheduleRun): string[] {
  return Object.entries(run.milestones)
    .filter(([, m]) => m.completeness === "incomplete")
    .map(([id]) => id)
    .sort();
}

// ---------------------------------------------------------------------------
// Milestone movement rows (before/after with lower-bound caveats)
// ---------------------------------------------------------------------------

/** How one run states a milestone finish. `lowerBound` keeps the "this is
 * not a finish date" caveat attached to the value it qualifies. */
export interface MilestoneFinish {
  /** ISO date, or null when the engine has neither a forecast nor a bound. */
  date: string | null;
  lowerBound: boolean;
}

export interface MilestoneMoveRow {
  id: string;
  before: MilestoneFinish;
  after: MilestoneFinish;
  /** True when the evaluation's diff recorded any change on the milestone. */
  moved: boolean;
  /** True when the scenario side is a late state (risk color). */
  lateAfter: boolean;
  target: string | null;
}

function finishOf(run: ScheduleRun, id: string): MilestoneFinish {
  const m = run.milestones[id];
  if (!m) return { date: null, lowerBound: false };
  if (m.projected_finish !== null) {
    return { date: m.projected_finish, lowerBound: false };
  }
  if (m.known_work_finish !== null && m.known_work_is_lower_bound) {
    return { date: m.known_work_finish, lowerBound: true };
  }
  return { date: null, lowerBound: false };
}

/** The finish rendered as text: "2027-02-05", "≥ 2027-03-04" for a lower
 * bound from known work only, or "no forecast". */
export function finishText(finish: MilestoneFinish): string {
  if (finish.date === null) return "no forecast";
  return finish.lowerBound ? `≥ ${finish.date}` : finish.date;
}

/** Every milestone of the evaluation, in id order, with its baseline and
 * scenario finishes and whether the diff moved it. Unmoved milestones stay
 * in the list so "no change" is said, not implied. */
export function milestoneMoves(evaluation: Evaluation): MilestoneMoveRow[] {
  const ids = new Set([
    ...Object.keys(evaluation.baseline.milestones),
    ...Object.keys(evaluation.scenario.milestones),
  ]);
  return [...ids].sort().map((id) => {
    const after = evaluation.scenario.milestones[id];
    const state = after ? milestoneState(after) : "unknown";
    return {
      id,
      before: finishOf(evaluation.baseline, id),
      after: finishOf(evaluation.scenario, id),
      moved: id in evaluation.diff.milestones,
      lateAfter: state === "late" || state === "late_more_unknown",
      target: after?.target_date ?? evaluation.baseline.milestones[id]?.target_date ?? null,
    };
  });
}

// ---------------------------------------------------------------------------
// Story movement rows (before/after timelines + exact field changes)
// ---------------------------------------------------------------------------

export interface StoryMoveRow {
  key: string;
  /** The diff's calendar-day delta between baseline and scenario finish
   * (date arithmetic recorded by the backend, not a schedule computation). */
  deltaCalendarDays: number | null;
  baseline: { start: string | null; finish: string | null };
  scenario: { start: string | null; finish: string | null };
  /** On the dependency-only critical path under the scenario run. */
  onCriticalPathAfter: boolean;
  /** The diff's exact field changes, for the exact-changes view. */
  fields: Record<string, FieldDiff>;
}

/** One row per story the diff moved, in key order. Start/finish come from
 * the two runs so a bar can be drawn even for fields the diff left out. */
export function storyMoves(evaluation: Evaluation): StoryMoveRow[] {
  const criticalAfter = new Set(evaluation.scenario.critical_path.critical_keys);
  return Object.keys(evaluation.diff.items)
    .sort()
    .map((key) => {
      const { delta_calendar_days, ...fields } = evaluation.diff.items[key];
      const pick = (run: ScheduleRun) => ({
        start: run.items[key]?.start_date ?? null,
        finish: run.items[key]?.finish_date ?? null,
      });
      return {
        key,
        deltaCalendarDays:
          typeof delta_calendar_days === "number" ? delta_calendar_days : null,
        baseline: pick(evaluation.baseline),
        scenario: pick(evaluation.scenario),
        onCriticalPathAfter: criticalAfter.has(key),
        fields: fields as Record<string, FieldDiff>,
      };
    });
}

/** Timeline window for the review's before/after bars: both runs' moved
 * stories and every milestone fit, so the baseline and scenario bars share
 * one scale. Null when there is nothing dated to draw. */
export function evaluationScale(evaluation: Evaluation): TimelineScale | null {
  const dates: string[] = [evaluation.as_of_date];
  for (const row of storyMoves(evaluation)) {
    for (const d of [
      row.baseline.start,
      row.baseline.finish,
      row.scenario.start,
      row.scenario.finish,
    ]) {
      if (d) dates.push(d);
    }
  }
  for (const run of [evaluation.baseline, evaluation.scenario]) {
    for (const m of Object.values(run.milestones)) {
      for (const d of [m.target_date, m.projected_finish, m.known_work_finish]) {
        if (d) dates.push(d);
      }
    }
  }
  return scaleFromDates(dates);
}
