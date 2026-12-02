// Pure helpers for the persistent Copilot panel (RC1-720), kept free of
// React and the DOM so vitest covers them directly (copilotLib.test.ts).

import type { ChangeSet, PageContext, WirePageContext } from "./types";

/** Distinct record keys named by a change set, in first-seen order across
 * the four change kinds. */
export function changeSetKeys(
  changes: ChangeSet | null | undefined,
): string[] {
  if (!changes) return [];
  const keys: string[] = [];
  for (const kind of [
    changes.target_date_changes,
    changes.finish_delays,
    changes.added_effort_minutes,
    changes.remaining_overrides,
  ]) {
    for (const key of Object.keys(kind ?? {})) {
      if (!keys.includes(key)) keys.push(key);
    }
  }
  return keys;
}

/** The single record an on-screen context points at - or null when it
 * points at none or several. Page context never guesses between records;
 * with more than one key on screen the question has to name one (or lean
 * on the conversation). */
export function soleKey(keys: readonly string[]): string | null {
  return keys.length === 1 ? keys[0] : null;
}

/** What goes on the wire as `page_context`: the view and the entity only.
 * The label is display-side; the server revalidates the entity and uses it
 * as the lowest-precedence reference source. */
export function wirePageContext(context: PageContext): WirePageContext {
  return { view: context.view, entity: context.entity };
}

/** The panel's context line: where the user is, and the record that will
 * ride along with the next question (when there is exactly one). */
export function describePageContext(context: PageContext): string {
  return context.entity
    ? `${context.label} · ${context.entity}`
    : context.label;
}
