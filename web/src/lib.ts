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
