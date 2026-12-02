// @vitest-environment jsdom
//
// RC1-721 component tests: the question-shaped evidence views render the
// authoritative facts with UI-formatted dates, citation chips stay
// restricted to backend-provided citations, raw details sit behind a
// closed-by-default disclosure, and an unknown evidence shape falls back
// to the readable fact tree.

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import EvidencePanel from "./EvidencePanel";
import type { AssistantTurn, ChatResponse } from "./types";

afterEach(cleanup);

function turn(overrides: Partial<ChatResponse>): AssistantTurn {
  return {
    role: "assistant",
    content: "answer",
    response: {
      answer: "answer",
      intent: "entity_status",
      grounded: true,
      citations: [],
      evidence: {},
      clarification: null,
      refusal: null,
      context: {},
      as_of_date: "2026-12-01",
      state_revision: 5,
      model: { narrator: "deterministic", model: null, gateway: null },
      ...overrides,
    },
  };
}

function renderPanel(t: AssistantTurn, onCite = vi.fn()) {
  render(
    <EvidencePanel
      turn={t}
      inspector={null}
      onCite={onCite}
      onCloseInspector={() => {}}
    />,
  );
  return onCite;
}

const STORY_EVIDENCE = {
  kind: "story",
  key: "PC-23",
  title: "Per-tenant quotas",
  status: "in_progress",
  assignee_id: "marcus",
  assignee_name: "Marcus Webb",
  epic_key: "PC-2",
  estimate_days: 8,
  due_date: "2027-01-12",
  started_at: "2026-11-20",
  completed_at: null,
  direct_blockers: [{ key: "PC-21", title: "Token bucket", status: "done" }],
  direct_dependents: [],
};

describe("story facts view", () => {
  it("renders the fact grid with UI-formatted dates (ISO in the title)", () => {
    renderPanel(
      turn({ evidence: STORY_EVIDENCE, citations: ["PC-23", "PC-2"] }),
    );
    const view = within(document.querySelector(".ev-view") as HTMLElement);
    expect(view.getByText("status")).toBeTruthy();
    expect(view.getByText("in progress")).toBeTruthy();
    expect(view.getByText("Marcus Webb", { exact: false })).toBeTruthy();
    const due = view.getByText("Jan 12, 2027");
    expect(due.getAttribute("title")).toBe("2027-01-12");
    // Same-year date omits the year.
    expect(view.getByText("Nov 20").getAttribute("title")).toBe("2026-11-20");
  });

  it("gates citation chips on backend citations only", () => {
    const onCite = renderPanel(
      // PC-21 (a direct blocker) is deliberately NOT in citations.
      turn({ evidence: STORY_EVIDENCE, citations: ["PC-23", "PC-2"] }),
    );
    const cited = screen.getAllByRole("button", { name: "PC-2" });
    fireEvent.click(cited[0]);
    expect(onCite).toHaveBeenCalledWith("PC-2");
    // PC-21 renders as plain text, never a clickable chip.
    expect(screen.queryByRole("button", { name: "PC-21" })).toBeNull();
    expect(screen.getAllByText("PC-21").length).toBeGreaterThan(0);
  });

  it("keeps raw evidence behind a closed-by-default disclosure", () => {
    renderPanel(turn({ evidence: STORY_EVIDENCE, citations: ["PC-23"] }));
    const summary = screen.getByText("Raw evidence");
    const details = summary.closest("details")!;
    expect(details.open).toBe(false);
  });

  it("shows an incomplete forecast's caveats, never a made-up date", () => {
    renderPanel(
      turn({
        intent: "timeline",
        evidence: {
          story: STORY_EVIDENCE,
          elapsed_working_days_since_start: 7,
          forecast: {
            start_date: "2026-12-02",
            finish_date: null,
            completeness: "incomplete",
            reasons: ["missing_remaining_effort"],
            assumptions: [],
          },
        },
        citations: ["PC-23"],
      }),
    );
    expect(screen.getByText("not available")).toBeTruthy();
    expect(screen.getByText("incomplete forecast")).toBeTruthy();
    expect(screen.getByText("remaining effort unknown")).toBeTruthy();
  });
});

describe("before/after view", () => {
  it("renders lower bounds with ≥ and labels them", () => {
    renderPanel(
      turn({
        intent: "whatif",
        evidence: {
          changes: { finish_delays: { "PC-23": { working_days: 5 } } },
          diff: {
            items: {
              "PC-23": {
                finish_date: { baseline: "2027-01-21", scenario: "2027-01-28" },
                delta_calendar_days: 7,
              },
            },
            milestones: {
              "march-launch": {
                known_work_finish: {
                  baseline: "2027-03-04",
                  scenario: "2027-03-10",
                },
              },
            },
            notes: [],
          },
        },
        citations: ["PC-23"],
      }),
    );
    expect(screen.getByText("+7d")).toBeTruthy();
    expect(screen.getAllByText(/≥/).length).toBeGreaterThan(0);
    expect(screen.getByText("lower bound only")).toBeTruthy();
    expect(screen.getByText("PC-23: finish delayed 5 working days")).toBeTruthy();
  });

  it("says absorbed explicitly when nothing moves", () => {
    renderPanel(
      turn({
        intent: "whatif",
        evidence: {
          changes: { finish_delays: { "PC-23": { working_days: 1 } } },
          diff: { items: {}, milestones: {}, notes: [] },
        },
        citations: ["PC-23"],
      }),
    );
    expect(screen.getByText(/Absorbed: nothing moves/)).toBeTruthy();
  });
});

describe("fallback", () => {
  it("renders the generic fact tree for an unrecognized evidence shape", () => {
    renderPanel(
      turn({
        intent: "risks",
        evidence: {
          unestimated: [{ key: "PC-41", title: "No estimate yet" }],
          novel_section: { some_field: "some value" },
        },
        citations: ["PC-41"],
      }),
    );
    // Fact-tree rendering: underscored keys become words, values verbatim.
    expect(screen.getByText("novel section")).toBeTruthy();
    expect(screen.getByText("some value")).toBeTruthy();
    // No question-shaped view claims this answer.
    expect(document.querySelector(".ev-view")).toBeNull();
    // And no extra raw-details disclosure wraps the tree: it IS the view.
    expect(screen.queryByText("Raw evidence")).toBeNull();
  });

  it("lists the backend citations as clickable sources", () => {
    const onCite = renderPanel(
      turn({
        intent: "risks",
        evidence: { unestimated: [{ key: "PC-41" }] },
        citations: ["PC-41"],
      }),
    );
    expect(screen.getByText(/Sources · 1/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "PC-41" })[0]);
    expect(onCite).toHaveBeenCalledWith("PC-41");
  });
});
