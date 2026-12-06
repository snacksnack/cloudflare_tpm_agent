// Pure helpers for the program board (RC1-718), kept free of React and the
// DOM so vitest covers them directly (web/src/boardLib.test.ts).
//
// Everything here is presentation over the deterministic engine payload:
// nothing recomputes a forecast, and every rule that interprets engine
// fields (milestone states, attention lists, activity sentences) is
// documented in docs/ui-decisions.md. The one derived number is a calendar
// -day difference between two payload dates, labeled as such there.

import { labelForCode, minutesAsDays } from "./lib";
import type {
  BoardData,
  BoardEpic,
  BoardStory,
  HistoryEvent,
  MilestoneForecast,
} from "./types";

// ---------------------------------------------------------------------------
// Milestone status vocabulary
// ---------------------------------------------------------------------------

/** The four milestone states (docs/ui-decisions.md). `late` and
 * `late_more_unknown` are the only states rendered in the risk color. */
export type MilestoneState = "on_track" | "late" | "unknown" | "late_more_unknown";

export const MILESTONE_STATE_LABELS: Record<MilestoneState, string> = {
  on_track: "On track",
  late: "Late",
  unknown: "Unknown",
  late_more_unknown: "Late, more unknown",
};

/** Map an engine milestone forecast onto the four-state vocabulary.
 *
 * - A full forecast (complete or assumption-dependent) with a target is
 *   `late` when the engine's slip_days > 0, else `on_track`.
 * - An incomplete forecast is `late_more_unknown` when the known-work lower
 *   bound alone already lands after the target: the engine cannot produce a
 *   finish date, but what it does know already misses. Otherwise it is
 *   `unknown` - data missing is not the same as late.
 * - No target date, or a full forecast the engine gave no slip for, is
 *   `unknown`: there is nothing to be on track against.
 */
export function milestoneState(
  milestone: Pick<
    MilestoneForecast,
    "completeness" | "target_date" | "known_work_finish" | "slip_days"
  >,
): MilestoneState {
  if (milestone.completeness === "incomplete") {
    if (
      milestone.target_date !== null &&
      milestone.known_work_finish !== null &&
      milestone.known_work_finish > milestone.target_date
    ) {
      return "late_more_unknown";
    }
    return "unknown";
  }
  if (milestone.slip_days === null) return "unknown";
  return milestone.slip_days > 0 ? "late" : "on_track";
}

/** Calendar days between two ISO dates (b - a). Pure date arithmetic on two
 * payload dates for display ("+9d"); never a schedule computation. */
export function calendarDaysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);
}

// ---------------------------------------------------------------------------
// Needs attention: delivery risks vs data gaps
// ---------------------------------------------------------------------------

/** One needs-attention line. `kind` separates what threatens a date (risk)
 * from what the engine cannot know (gap). */
export interface AttentionItem {
  kind: "risk" | "gap";
  text: string;
  storyKeys: string[];
  owners: string[];
  /** Milestone ids whose story set includes an affected story. */
  milestoneIds: string[];
}

function milestonesHit(
  keys: readonly string[],
  milestones: readonly MilestoneForecast[],
): string[] {
  return milestones
    .filter((m) => keys.some((k) => m.story_keys.includes(k)))
    .map((m) => m.id);
}

function uniqueSorted(values: readonly (string | null)[]): string[] {
  return [...new Set(values.filter((v): v is string => v !== null))].sort();
}

/** Derive the needs-attention lists from the board payload.
 *
 * Risks (threats to a date): assignees whose remaining work cannot fit the
 * capacity calendar, stories whose forecast lands past their due date, and
 * stories already overdue at the as-of date.
 *
 * Gaps (missing data): non-done stories grouped by the engine's incomplete
 * -forecast reason codes. `upstream_forecast_incomplete` is excluded: it is
 * the downstream shadow of another listed gap, not a gap of its own.
 */
export function attentionItems(board: BoardData): {
  risks: AttentionItem[];
  gaps: AttentionItem[];
} {
  const stories: (BoardStory & { epicKey: string })[] = board.epics.flatMap(
    (epic: BoardEpic) => epic.stories.map((s) => ({ ...s, epicKey: epic.key })),
  );

  const risks: AttentionItem[] = [];
  for (const entry of board.overcommitment) {
    const keys = entry.unfinished.map((u) => u.key);
    risks.push({
      kind: "risk",
      text: `Overcommitted: ${minutesAsDays(entry.remaining_minutes_total)} of remaining work won't fit the capacity calendar`,
      storyKeys: keys,
      owners: [entry.assignee],
      milestoneIds: milestonesHit(keys, board.milestones),
    });
  }
  for (const story of stories) {
    if (story.status === "done") continue;
    if (story.forecast.forecast_beyond_due && story.due_date && story.forecast.finish_date) {
      const days = calendarDaysBetween(story.due_date, story.forecast.finish_date);
      risks.push({
        kind: "risk",
        text: `${story.key} forecast ${days}d past due`,
        storyKeys: [story.key],
        owners: uniqueSorted([story.assignee_name ?? story.assignee_id]),
        milestoneIds: milestonesHit([story.key], board.milestones),
      });
    } else if (story.forecast.overdue_at_as_of) {
      risks.push({
        kind: "risk",
        text: `${story.key} overdue, still ${story.status.replace(/_/g, " ")}`,
        storyKeys: [story.key],
        owners: uniqueSorted([story.assignee_name ?? story.assignee_id]),
        milestoneIds: milestonesHit([story.key], board.milestones),
      });
    }
  }

  const byReason = new Map<string, (BoardStory & { epicKey: string })[]>();
  for (const story of stories) {
    if (story.status === "done") continue;
    for (const code of story.forecast.reasons) {
      if (code === "upstream_forecast_incomplete") continue;
      const bucket = byReason.get(code) ?? [];
      bucket.push(story);
      byReason.set(code, bucket);
    }
  }
  const gaps: AttentionItem[] = [...byReason.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([code, affected]) => {
      const keys = affected.map((s) => s.key).sort();
      return {
        kind: "gap" as const,
        text: labelForCode(code),
        storyKeys: keys,
        owners: uniqueSorted(
          affected.map((s) => s.assignee_name ?? s.assignee_id),
        ),
        milestoneIds: milestonesHit(keys, board.milestones),
      };
    });

  return { risks, gaps };
}

/** Story keys that appear in any needs-attention line: these stay visible
 * when an epic's quiet stories are folded away. */
export function attentionStoryKeys(board: BoardData): Set<string> {
  const { risks, gaps } = attentionItems(board);
  return new Set([...risks, ...gaps].flatMap((item) => item.storyKeys));
}

// ---------------------------------------------------------------------------
// Program summary line
// ---------------------------------------------------------------------------

/** Deterministic one-line program summary from payload counts alone. */
export function programSummary(board: BoardData): string {
  const epics = board.epics.length;
  const milestones = board.milestones.length;
  const counts = new Map<MilestoneState, number>();
  for (const milestone of board.milestones) {
    const state = milestoneState(milestone);
    counts.set(state, (counts.get(state) ?? 0) + 1);
  }
  const parts = (
    ["late", "late_more_unknown", "unknown", "on_track"] as MilestoneState[]
  )
    .filter((state) => counts.has(state))
    .map(
      (state) =>
        `${counts.get(state)} ${MILESTONE_STATE_LABELS[state].toLowerCase()}`,
    );
  const shape = `${epics} epic${epics === 1 ? "" : "s"} toward ${milestones} milestone${milestones === 1 ? "" : "s"}`;
  return parts.length > 0 ? `${shape}: ${parts.join(", ")}.` : `${shape}.`;
}

// ---------------------------------------------------------------------------
// Timeline scale
// ---------------------------------------------------------------------------

export interface TimelineScale {
  /** ISO first and last date of the drawn window. */
  min: string;
  max: string;
  /** Month tick positions: label + percent offset from the left edge. */
  ticks: { label: string; percent: number }[];
}

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

/** Percent offset of an ISO date inside the scale window, clamped 0..100. */
export function timelinePercent(scale: TimelineScale, date: string): number {
  const span = Date.parse(scale.max) - Date.parse(scale.min);
  if (span <= 0) return 0;
  const offset = Date.parse(date) - Date.parse(scale.min);
  return Math.min(100, Math.max(0, (offset / span) * 100));
}

/** Build the shared timeline window for the whole board: every forecast
 * start/finish, due date, known-work bound, and milestone target fits, with
 * a few days of margin so edge bars stay visible. Returns null when no
 * story has any date to draw. */
export function timelineScale(board: BoardData): TimelineScale | null {
  const dates: string[] = [board.as_of_date];
  for (const epic of board.epics) {
    for (const story of epic.stories) {
      for (const d of [
        story.forecast.start_date,
        story.forecast.finish_date,
        story.due_date,
      ]) {
        if (d) dates.push(d);
      }
    }
  }
  for (const milestone of board.milestones) {
    for (const d of [
      milestone.target_date,
      milestone.projected_finish,
      milestone.known_work_finish,
    ]) {
      if (d) dates.push(d);
    }
  }
  return scaleFromDates(dates);
}

/** The scale-building core of `timelineScale`, shared with the scenario
 * review's before/after timelines (scenarioLib). Needs at least two dates
 * to span a window. */
export function scaleFromDates(dates: readonly string[]): TimelineScale | null {
  if (dates.length <= 1) return null;
  const sorted = [...dates].sort();
  const pad = (iso: string, days: number) =>
    new Date(Date.parse(iso) + days * 86_400_000).toISOString().slice(0, 10);
  const min = pad(sorted[0], -4);
  const max = pad(sorted[sorted.length - 1], 4);

  const ticks: TimelineScale["ticks"] = [];
  const scale: TimelineScale = { min, max, ticks };
  const cursor = new Date(Date.parse(min));
  cursor.setUTCDate(1);
  cursor.setUTCMonth(cursor.getUTCMonth() + 1);
  while (cursor.toISOString().slice(0, 10) < max) {
    const iso = cursor.toISOString().slice(0, 10);
    ticks.push({
      label: MONTHS[cursor.getUTCMonth()],
      percent: timelinePercent(scale, iso),
    });
    cursor.setUTCMonth(cursor.getUTCMonth() + 1);
  }
  return scale;
}

// ---------------------------------------------------------------------------
// Readable activity
// ---------------------------------------------------------------------------

export interface ActivityGroup {
  /** The event rendered as the group's headline. */
  headline: HistoryEvent;
  sentence: string;
  /** Raw events folded under the headline (same actor, same instant as a
   * proposal_applied event: the apply writes them in one transaction). */
  folded: HistoryEvent[];
}

const STATUS_LABELS: Record<string, string> = {
  backlog: "Backlog",
  in_progress: "In progress",
  blocked: "Blocked",
  in_review: "In review",
  done: "Done",
};

function parseMaybeJson(value: string | null): unknown {
  if (value === null) return null;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

/** One readable sentence per history event. Unknown event types fall back
 * to "<entity> <type words>" so a new backend event is shown, never
 * hidden. */
export function describeEvent(event: HistoryEvent): string {
  const who = event.actor_name ?? event.actor_id;
  const value = (v: string | null) => v ?? "none";
  switch (event.event_type) {
    case "created":
      return `${event.entity_key} created · ${who}`;
    case "status_changed":
      return `${event.entity_key} moved to ${
        STATUS_LABELS[event.new_value ?? ""] ?? value(event.new_value)
      } · ${who}`;
    case "estimate_changed": {
      const days = (v: string | null) => (v === null ? "none" : `${v}d`);
      return `${event.entity_key} estimate ${days(event.old_value)} → ${days(event.new_value)} · ${who}`;
    }
    case "assignee_changed":
      return `${event.entity_key} reassigned ${value(event.old_value)} → ${value(event.new_value)} · ${who}`;
    case "due_date_changed":
      return `${event.entity_key} due date ${value(event.old_value)} → ${value(event.new_value)} · ${who}`;
    case "sprint_changed":
      return `${event.entity_key} sprint ${value(event.old_value)} → ${value(event.new_value)} · ${who}`;
    case "target_date_changed":
      return `${event.entity_key} target ${value(event.old_value)} → ${value(event.new_value)} · ${who}`;
    case "finish_constraint_changed":
      return `${event.entity_key} will not finish before ${value(event.new_value)} · reported by ${who}`;
    case "remaining_effort_changed": {
      const from = event.old_value === null ? "unreported" : minutesAsDays(Number(event.old_value));
      return `${event.entity_key} remaining effort ${from} → ${minutesAsDays(Number(event.new_value))} · reported by ${who}`;
    }
    case "proposal_created": {
      const detail = parseMaybeJson(event.new_value);
      const title =
        detail !== null && typeof detail === "object" && "title" in detail
          ? String((detail as { title: unknown }).title)
          : null;
      return `Proposal ${event.entity_key} created${title ? ` · "${title}"` : ""} · ${who}`;
    }
    case "proposal_applied": {
      const detail = parseMaybeJson(event.new_value);
      const n =
        detail !== null && typeof detail === "object" && "mutations_applied" in detail
          ? Number((detail as { mutations_applied: unknown }).mutations_applied)
          : null;
      return `Proposal ${event.entity_key} applied${
        n !== null ? ` · ${n} change${n === 1 ? "" : "s"}` : ""
      } · approved by ${who}`;
    }
    case "proposal_rejected":
      return `Proposal ${event.entity_key} rejected · ${who}`;
    case "proposal_stale":
      return `Proposal ${event.entity_key} marked stale · ${who}`;
    default:
      return `${event.entity_key} ${event.event_type.replace(/_/g, " ")} · ${who}`;
  }
}

/** Group history events for display. An apply writes its mutation events,
 * the applied marker, and the audit event in one transaction with one
 * timestamp and one actor; those raw events fold under the
 * `proposal_applied` headline so the list reads as what happened, with the
 * mechanics one disclosure away. Everything else is its own group. Input
 * order (newest first from the API) is preserved. */
export function groupActivity(events: readonly HistoryEvent[]): ActivityGroup[] {
  const applies = events.filter((e) => e.event_type === "proposal_applied");
  const foldedIds = new Set<number>();
  const foldedBy = new Map<number, HistoryEvent[]>();
  for (const apply of applies) {
    const folded = events.filter(
      (e) =>
        e.id !== apply.id &&
        e.occurred_at === apply.occurred_at &&
        e.actor_id === apply.actor_id &&
        e.event_type !== "proposal_applied",
    );
    foldedBy.set(apply.id, folded);
    for (const e of folded) foldedIds.add(e.id);
  }
  const groups: ActivityGroup[] = [];
  for (const event of events) {
    if (foldedIds.has(event.id)) continue;
    groups.push({
      headline: event,
      sentence: describeEvent(event),
      folded: foldedBy.get(event.id) ?? [],
    });
  }
  return groups;
}
