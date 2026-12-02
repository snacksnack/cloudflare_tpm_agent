import { describe, expect, it } from "vitest";
import { lastUserMessage, optionMessage, segmentAnswer, usageEntries, wireConversation } from "./lib";
import type { AssistantTurn, ChatResponse, Turn } from "./types";

describe("segmentAnswer", () => {
  it("turns bracketed cited ids into citation segments", () => {
    expect(
      segmentAnswer("[PC-23] starts after [telemetry-ga].", ["PC-23", "telemetry-ga"]),
    ).toEqual([
      { kind: "citation", id: "PC-23" },
      { kind: "text", text: " starts after " },
      { kind: "citation", id: "telemetry-ga" },
      { kind: "text", text: "." },
    ]);
  });

  it("leaves bracketed tokens the backend did not cite as plain text", () => {
    // The model cannot mint a clickable reference: only ids in `citations`
    // (which the backend bounds to the evidence) become links.
    expect(segmentAnswer("see [PC-99] and [PC-1]", ["PC-1"])).toEqual([
      { kind: "text", text: "see [PC-99] and " },
      { kind: "citation", id: "PC-1" },
    ]);
  });

  it("handles answers with no citations", () => {
    expect(segmentAnswer("plain text", [])).toEqual([
      { kind: "text", text: "plain text" },
    ]);
  });

  it("handles repeated citations and adjacent brackets", () => {
    expect(segmentAnswer("[PC-1][PC-1]", ["PC-1"])).toEqual([
      { kind: "citation", id: "PC-1" },
      { kind: "citation", id: "PC-1" },
    ]);
  });
});

describe("optionMessage", () => {
  it("sends the label for which-record options (explicit key resolution)", () => {
    expect(
      optionMessage({ label: "PC-14: Rate limiting for ingest", key: "PC-14" }, "who owns it?"),
    ).toBe("PC-14: Rate limiting for ingest");
  });

  it("re-asks the original request as a what-if on the what-if redirect", () => {
    expect(
      optionMessage(
        { label: "Evaluate as a what-if", changes: {} },
        "move PC-27's due date to 2027-01-15",
      ),
    ).toBe("what if move PC-27's due date to 2027-01-15");
  });

  it("re-asks the original request as a proposal on the proposal redirect", () => {
    expect(
      optionMessage(
        { label: "Create a proposal (planner role)", changes: {} },
        "move PC-27's due date to 2027-01-15",
      ),
    ).toBe("propose this change: move PC-27's due date to 2027-01-15");
  });

  it("prefixes change-disambiguation labels with 'what if'", () => {
    expect(
      optionMessage(
        { label: "PC-23 slips 5 working days", changes: {} },
        "what if PC-23 takes another week?",
      ),
    ).toBe("what if PC-23 slips 5 working days");
  });
});

function assistantTurn(context: Record<string, unknown>): AssistantTurn {
  return {
    role: "assistant",
    content: "answer",
    response: { context } as unknown as ChatResponse,
  };
}

describe("wireConversation", () => {
  it("echoes assistant contexts verbatim and caps the window", () => {
    const context = { intent: "whatif", state_revision: 7, changes: { x: 1 } };
    const turns: Turn[] = [
      { role: "user", content: "old" },
      { role: "user", content: "if PC-23 slips a week, what moves?" },
      assistantTurn(context),
    ];
    expect(wireConversation(turns, 2)).toEqual([
      { role: "user", content: "if PC-23 slips a week, what moves?" },
      { role: "assistant", content: "answer", context },
    ]);
  });

  it("omits context on user turns", () => {
    expect(wireConversation([{ role: "user", content: "hi" }])).toEqual([
      { role: "user", content: "hi" },
    ]);
  });
});

describe("lastUserMessage", () => {
  it("returns the most recent user turn's content", () => {
    const turns: Turn[] = [
      { role: "user", content: "first" },
      assistantTurn({}),
      { role: "user", content: "second" },
      assistantTurn({}),
    ];
    expect(lastUserMessage(turns)).toBe("second");
  });

  it("returns empty for no user turns", () => {
    expect(lastUserMessage([])).toBe("");
  });
});

// ---------------------------------------------------------------------------
// RC1-710 helpers
// ---------------------------------------------------------------------------

import {
  buildChangeSet,
  criticalPathMovement,
  describeChangeSet,
  isStalePending,
  labelForCode,
  minutesAsDays,
  type BuilderRow,
} from "./lib";

describe("criticalPathMovement", () => {
  it("reports entered and left keys sorted", () => {
    expect(
      criticalPathMovement(["PC-1", "PC-2", "PC-3"], ["PC-3", "PC-9", "PC-4"]),
    ).toEqual({ entered: ["PC-4", "PC-9"], left: ["PC-1", "PC-2"] });
  });

  it("is empty when membership is unchanged (absorbed change)", () => {
    expect(criticalPathMovement(["PC-1"], ["PC-1"])).toEqual({
      entered: [],
      left: [],
    });
  });
});

describe("buildChangeSet", () => {
  it("builds all four kinds, converting days to engine minutes", () => {
    const rows: BuilderRow[] = [
      { kind: "target_date_changes", key: "M-1", date: "2027-01-15" },
      { kind: "finish_delays", key: "PC-23", days: 5, delayMode: "working_days" },
      { kind: "finish_delays", key: "PC-24", date: "2027-02-01", delayMode: "not_before" },
      { kind: "added_effort_minutes", key: "PC-27", days: 2.5 },
      { kind: "remaining_overrides", key: "PC-16", days: 0 },
    ];
    expect(buildChangeSet(rows)).toEqual({
      errors: [],
      changes: {
        target_date_changes: { "M-1": "2027-01-15" },
        finish_delays: {
          "PC-23": { working_days: 5 },
          "PC-24": { not_before: "2027-02-01" },
        },
        added_effort_minutes: { "PC-27": 1200 },
        remaining_overrides: { "PC-16": 0 },
      },
    });
  });

  it("rejects bad rows with named errors and returns no change set", () => {
    const { changes, errors } = buildChangeSet([
      { kind: "target_date_changes", key: "PC-1", date: "Jan 15" },
      { kind: "finish_delays", key: "PC-2", days: 0.5, delayMode: "working_days" },
      { kind: "added_effort_minutes", key: "PC-3", days: 0 },
      { kind: "target_date_changes", key: "" },
    ]);
    expect(changes).toBeNull();
    expect(errors).toHaveLength(4);
    expect(errors[0]).toMatch(/ISO date/);
    expect(errors[1]).toMatch(/working days/);
    expect(errors[2]).toMatch(/added effort/);
    expect(errors[3]).toMatch(/pick a story/);
  });

  it("rejects duplicate key within one kind and empty row lists", () => {
    const dup = buildChangeSet([
      { kind: "remaining_overrides", key: "PC-1", days: 1 },
      { kind: "remaining_overrides", key: "PC-1", days: 2 },
    ]);
    expect(dup.changes).toBeNull();
    expect(dup.errors[0]).toMatch(/already has/);
    expect(buildChangeSet([]).changes).toBeNull();
  });
});

describe("describeChangeSet", () => {
  it("summarizes each change kind distinctly", () => {
    expect(
      describeChangeSet({
        target_date_changes: { "M-1": "2027-01-15" },
        finish_delays: {
          "PC-23": { working_days: 1 },
          "PC-24": { not_before: "2027-02-01" },
        },
        added_effort_minutes: { "PC-27": 1200 },
        remaining_overrides: { "PC-16": 960 },
      }),
    ).toEqual([
      "M-1: due/target date -> 2027-01-15",
      "PC-23: finish delayed 1 working day",
      "PC-24: will not finish before 2027-02-01",
      "PC-27: +2.5d effort",
      "PC-16: remaining effort set to 2d",
    ]);
  });
});

describe("isStalePending", () => {
  it("flags only open proposals whose base revision moved", () => {
    expect(isStalePending({ status: "open", base_revision: 1 }, 2)).toBe(true);
    expect(isStalePending({ status: "open", base_revision: 2 }, 2)).toBe(false);
    expect(isStalePending({ status: "applied", base_revision: 1 }, 2)).toBe(false);
    expect(isStalePending({ status: "open", base_revision: 1 }, null)).toBe(false);
  });
});

describe("usageEntries", () => {
  it("keeps primitive usage fields and drops nested objects (live Workers AI shape)", () => {
    expect(
      usageEntries({
        prompt_tokens: 662,
        completion_tokens: 92,
        total_tokens: 754,
        prompt_tokens_details: { cached_tokens: 0 },
        neurons: 36.49608612060547,
      }),
    ).toEqual([
      "prompt_tokens 662",
      "completion_tokens 92",
      "total_tokens 754",
      "neurons 36.49608612060547",
    ]);
  });
});

describe("formatting helpers", () => {
  it("renders minutes as effort days and labels codes", () => {
    expect(minutesAsDays(480)).toBe("1d");
    expect(minutesAsDays(1200)).toBe("2.5d");
    expect(minutesAsDays(null)).toBe("?");
    expect(labelForCode("missing_remaining_effort")).toBe(
      "remaining effort unknown",
    );
    expect(labelForCode("some_future_code")).toBe("some future code");
  });
});
