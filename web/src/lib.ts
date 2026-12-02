// Pure helpers for the chat view, kept free of React and the DOM so vitest
// covers them directly (web/src/lib.test.ts).

import type { ClarificationOption, Turn, WireTurn } from "./types";

// ---------------------------------------------------------------------------
// Answer segmentation: find clickable citations in the prose
// ---------------------------------------------------------------------------

export type AnswerSegment =
  | { kind: "text"; text: string }
  | { kind: "citation"; id: string };

/** Split an answer into text and citation segments. A bracketed token
 * becomes a citation only when the backend listed it in `citations`
 * (citations ⊆ evidence ids, enforced server-side); anything else stays
 * verbatim text, so the model cannot mint a clickable reference. */
export function segmentAnswer(
  answer: string,
  citations: readonly string[],
): AnswerSegment[] {
  const valid = new Set(citations);
  const segments: AnswerSegment[] = [];
  let cursor = 0;
  const re = /\[([^[\]]+)\]/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(answer)) !== null) {
    if (valid.has(match[1])) {
      if (match.index > cursor) {
        segments.push({ kind: "text", text: answer.slice(cursor, match.index) });
      }
      segments.push({ kind: "citation", id: match[1] });
      cursor = match.index + match[0].length;
    }
  }
  if (cursor < answer.length) {
    segments.push({ kind: "text", text: answer.slice(cursor) });
  }
  return segments;
}

// ---------------------------------------------------------------------------
// Clarification options -> the message a click sends
// ---------------------------------------------------------------------------

/** Derive the chat message a clarification-option click sends. The backend
 * has no option-selection protocol: options are answered with ordinary
 * messages, and these phrasings are the ones the backend's deterministic
 * router documents for each option shape. `originalMessage` is the user
 * message that triggered the clarification. */
export function optionMessage(
  option: ClarificationOption,
  originalMessage: string,
): string {
  if (option.key) {
    // "Which of these do you mean?" - the label carries the explicit
    // record key, which reference resolution prefers over everything.
    return option.label;
  }
  if (/what.?if/i.test(option.label)) {
    // Mutation redirect: re-ask the original request as a what-if.
    return `what if ${originalMessage}`;
  }
  if (/proposal/i.test(option.label)) {
    // Mutation redirect: raise the original request as a proposal.
    return `propose this change: ${originalMessage}`;
  }
  // Change disambiguation ("PC-23 slips 5 working days" vs "PC-23 needs 5
  // more days of work"): labels are built to parse as change phrases.
  return `what if ${option.label}`;
}

// ---------------------------------------------------------------------------
// Conversation echo
// ---------------------------------------------------------------------------

/** Turns to echo back on the next POST /api/chat. Assistant turns carry
 * their response `context` verbatim: that context holds the entities and
 * the state revision follow-ups and "apply that change" bind to, and the
 * backend revalidates all of it server-side. Capped to the most recent
 * turns to bound the payload. */
export function wireConversation(turns: readonly Turn[], cap = 12): WireTurn[] {
  return turns.slice(-cap).map((turn) =>
    turn.role === "assistant"
      ? { role: turn.role, content: turn.content, context: turn.response.context }
      : { role: turn.role, content: turn.content },
  );
}

/** The user message that a clarification in `turns` is asking about: the
 * latest user turn before the end of the conversation. */
export function lastUserMessage(turns: readonly Turn[]): string {
  for (let i = turns.length - 1; i >= 0; i -= 1) {
    const turn = turns[i];
    if (turn.role === "user") return turn.content;
  }
  return "";
}

// ---------------------------------------------------------------------------
// RC1-710: board + scenario review helpers (pure, vitest-covered)
// ---------------------------------------------------------------------------

import type { ChangeKind, ChangeSet, Proposal } from "./types";

export const MINUTES_PER_EFFORT_DAY = 480;

/** Render engine minutes as effort-days ("2d", "2.5d"). */
export function minutesAsDays(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined) return "?";
  const days = minutes / MINUTES_PER_EFFORT_DAY;
  const rounded = Math.round(days * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded}d`;
}

/** Human labels for the engine's machine-readable completeness reason and
 * assumption codes (src/scheduler.py). Unknown codes fall back verbatim so
 * a new engine code is shown, never hidden. */
const CODE_LABELS: Record<string, string> = {
  dependency_cycle: "in a dependency cycle",
  missing_remaining_effort: "remaining effort unknown",
  unknown_blocker_resolution: "externally blocked, resolution unknown",
  missing_assignee_capacity: "no assignee capacity",
  capacity_calendar_exhausted: "capacity calendar exhausted",
  upstream_forecast_incomplete: "an upstream forecast is incomplete",
  remaining_defaulted_to_estimate: "remaining effort assumed equal to estimate",
  unknown_competing_work: "competing work for the assignee is unknown",
  upstream_assumption: "depends on an assumed upstream date",
  started_overrides_dependencies: "observed start overrides dependencies",
  dependency_only_full_day_duration:
    "dependency-only: one dedicated effort-day per working day",
};

export function labelForCode(code: string): string {
  return CODE_LABELS[code] ?? code.replace(/_/g, " ");
}

/** Which stories enter and leave the critical path between two runs.
 * Movement here is membership change; an empty result with equal inputs
 * means the critical path did not move. */
export function criticalPathMovement(
  baseline: readonly string[],
  scenario: readonly string[],
): { entered: string[]; left: string[] } {
  const before = new Set(baseline);
  const after = new Set(scenario);
  return {
    entered: [...after].filter((key) => !before.has(key)).sort(),
    left: [...before].filter((key) => !after.has(key)).sort(),
  };
}

// --- scenario builder ------------------------------------------------------

/** One row of the scenario builder form. Values arrive as the user typed
 * them; buildChangeSet validates and converts (days -> engine minutes). */
export interface BuilderRow {
  kind: ChangeKind;
  key: string;
  date?: string; // target_date_changes; finish_delays in not_before mode
  days?: number; // finish_delays working days; effort kinds in days
  delayMode?: "working_days" | "not_before";
}

export const CHANGE_KIND_LABELS: Record<ChangeKind, string> = {
  target_date_changes: "Move a due/target date",
  finish_delays: "Report a finish delay",
  added_effort_minutes: "Add effort",
  remaining_overrides: "Override remaining effort",
};

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Validate builder rows into the API change-set shape. Returns the change
 * set only when every row is valid; errors name the offending row. The four
 * change kinds stay distinct - nothing is coerced between them. */
export function buildChangeSet(rows: readonly BuilderRow[]): {
  changes: ChangeSet | null;
  errors: string[];
} {
  const errors: string[] = [];
  const changes: ChangeSet = {};
  const seen = new Set<string>();
  rows.forEach((row, index) => {
    const label = `row ${index + 1}`;
    const key = row.key.trim();
    if (!key) {
      errors.push(`${label}: pick a story or milestone`);
      return;
    }
    const dedupe = `${row.kind}:${key}`;
    if (seen.has(dedupe)) {
      errors.push(`${label}: ${key} already has a ${CHANGE_KIND_LABELS[row.kind]} change`);
      return;
    }
    seen.add(dedupe);
    if (row.kind === "target_date_changes") {
      if (!row.date || !ISO_DATE.test(row.date)) {
        errors.push(`${label}: ${key} needs an ISO date (YYYY-MM-DD)`);
        return;
      }
      (changes.target_date_changes ??= {})[key] = row.date;
      return;
    }
    if (row.kind === "finish_delays") {
      if (row.delayMode === "not_before") {
        if (!row.date || !ISO_DATE.test(row.date)) {
          errors.push(`${label}: ${key} needs an ISO not-before date`);
          return;
        }
        (changes.finish_delays ??= {})[key] = { not_before: row.date };
      } else {
        if (!row.days || !Number.isInteger(row.days) || row.days < 1) {
          errors.push(`${label}: ${key} needs a whole number of working days (>= 1)`);
          return;
        }
        (changes.finish_delays ??= {})[key] = { working_days: row.days };
      }
      return;
    }
    // Effort kinds: days -> integer engine minutes.
    const minDays = row.kind === "remaining_overrides" ? 0 : 1 / MINUTES_PER_EFFORT_DAY;
    if (
      row.days === undefined ||
      Number.isNaN(row.days) ||
      row.days < minDays
    ) {
      errors.push(
        row.kind === "remaining_overrides"
          ? `${label}: ${key} needs remaining effort in days (>= 0)`
          : `${label}: ${key} needs added effort in days (> 0)`,
      );
      return;
    }
    const minutes = Math.round(row.days * MINUTES_PER_EFFORT_DAY);
    if (row.kind === "added_effort_minutes") {
      (changes.added_effort_minutes ??= {})[key] = Math.max(1, minutes);
    } else {
      (changes.remaining_overrides ??= {})[key] = minutes;
    }
  });
  if (errors.length > 0 || rows.length === 0) {
    return { changes: null, errors };
  }
  return { changes, errors };
}

/** Human one-liners for a change set, used on scenario cards and the
 * proposal review screen. */
export function describeChangeSet(changes: ChangeSet): string[] {
  const lines: string[] = [];
  for (const [key, date] of Object.entries(changes.target_date_changes ?? {})) {
    lines.push(`${key}: due/target date -> ${date}`);
  }
  for (const [key, spec] of Object.entries(changes.finish_delays ?? {})) {
    lines.push(
      spec.not_before !== undefined
        ? `${key}: will not finish before ${spec.not_before}`
        : `${key}: finish delayed ${spec.working_days} working day${spec.working_days === 1 ? "" : "s"}`,
    );
  }
  for (const [key, minutes] of Object.entries(
    changes.added_effort_minutes ?? {},
  )) {
    lines.push(`${key}: +${minutesAsDays(minutes)} effort`);
  }
  for (const [key, minutes] of Object.entries(
    changes.remaining_overrides ?? {},
  )) {
    lines.push(`${key}: remaining effort set to ${minutesAsDays(minutes)}`);
  }
  return lines;
}

/** An open proposal whose base revision no longer matches the live state
 * will be refused at apply time (the server re-checks); surface it before
 * the approver clicks. */
export function isStalePending(
  proposal: Pick<Proposal, "status" | "base_revision">,
  currentRevision: number | null,
): boolean {
  return (
    proposal.status === "open" &&
    currentRevision !== null &&
    proposal.base_revision !== currentRevision
  );
}

/** Primitive usage entries for the Details token row. Live Workers AI
 * usage nests objects (e.g. prompt_tokens_details), which would render
 * as "[object Object]"; only numbers and strings are shown. */
export function usageEntries(usage: Record<string, unknown>): string[] {
  return Object.entries(usage)
    .filter(([, v]) => typeof v === "number" || typeof v === "string")
    .map(([k, v]) => `${k} ${v}`);
}
