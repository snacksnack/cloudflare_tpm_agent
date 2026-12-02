import { describe, expect, it } from "vitest";
import { lastUserMessage, optionMessage, segmentAnswer, wireConversation } from "./lib";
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
