// @vitest-environment jsdom
//
// Guided scenario workflow (RC1-719): the define → review → save/propose
// progression, assumptions rendered above the impact, explicit Evaluate,
// and role-disabled actions that explain themselves while the server stays
// authoritative.

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Scenarios from "./Scenarios";
import type { BoardData, Evaluation, Role, User } from "./types";

const api = vi.hoisted(() => ({
  listScenarios: vi.fn(),
  createScenario: vi.fn(),
  deleteScenario: vi.fn(),
  evaluateWhatIf: vi.fn(),
  evaluateScenario: vi.fn(),
  createProposal: vi.fn(),
}));

vi.mock("./api", () => {
  class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  }
  return { ApiError, ...api };
});

function user(role: Role): User {
  return { id: `demo-${role}`, name: `Demo ${role}`, role };
}

function board(): BoardData {
  return {
    as_of_date: "2026-12-01",
    state_revision: 3,
    epics: [
      {
        key: "EP-1",
        name: "Epic",
        goal: "",
        status: "active",
        owner_id: null,
        owner_name: null,
        target_date: null,
        rollup: {
          stories_total: 2,
          status_counts: {},
          percent_complete: 0,
          unestimated_count: 0,
          incomplete_forecasts: 0,
        },
        stories: [story("PC-14", "Metrics schema v2"), story("PC-15", "Ingest")],
      },
    ],
    milestones: [
      {
        id: "ms-1",
        name: "Telemetry GA",
        epic_keys: ["EP-1"],
        target_date: "2027-02-01",
        story_keys: ["PC-14"],
        completeness: "complete",
        reasons: [],
        assumptions: [],
        projected_finish: "2027-01-20",
        slip_days: 0,
        known_work_finish: null,
        known_work_is_lower_bound: false,
      },
    ],
    critical_path: { critical_keys: ["PC-14"], assumptions: [], note: "" },
    overcommitment: [],
    unknown_work_by_assignee: {},
    cycles: [],
  };
}

function story(key: string, title: string): BoardData["epics"][0]["stories"][0] {
  return {
    key,
    title,
    status: "in_progress",
    assignee_id: null,
    assignee_name: null,
    priority: null,
    labels: [],
    estimate_days: 3,
    due_date: null,
    sprint_id: null,
    blockers: [],
    dependents: [],
    unresolved_blockers: [],
    forecast: {
      start_date: "2027-01-04",
      finish_date: "2027-01-21",
      completeness: "complete",
      reasons: [],
      assumptions: [],
      remaining_minutes: 960,
      remaining_source: "estimate_default",
      overdue_at_as_of: false,
      forecast_beyond_due: false,
      on_critical_path: false,
      slack_days: null,
    },
  };
}

function evaluation(stateRevision = 3): Evaluation {
  const item = (finish: string) => ({
    start_date: "2027-01-04",
    finish_date: finish,
    completeness: "complete" as const,
    reasons: [],
    assumptions: [],
  });
  const milestone = (finish: string) => ({
    id: "ms-1",
    target_date: "2027-02-01",
    story_keys: ["PC-14"],
    completeness: "assumption_dependent" as const,
    reasons: [],
    assumptions: ["remaining_defaulted_to_estimate"],
    projected_finish: finish,
    slip_days: finish > "2027-02-01" ? 4 : 0,
    known_work_finish: null,
    known_work_is_lower_bound: false,
  });
  return {
    as_of_date: "2026-12-01",
    state_revision: stateRevision,
    changes: { finish_delays: { "PC-14": { not_before: "2027-01-28" } } },
    baseline: {
      items: { "PC-14": item("2027-01-21") },
      milestones: { "ms-1": milestone("2027-02-01") },
      critical_path: { critical_keys: ["PC-14"], note: "", assumptions: [] },
    },
    scenario: {
      items: { "PC-14": item("2027-01-28") },
      milestones: { "ms-1": milestone("2027-02-05") },
      critical_path: {
        critical_keys: ["PC-14", "PC-15"],
        note: "",
        assumptions: [],
      },
    },
    diff: {
      items: {
        "PC-14": {
          finish_date: { baseline: "2027-01-21", scenario: "2027-01-28" },
          delta_calendar_days: 7,
        },
      } as unknown as Evaluation["diff"]["items"],
      milestones: {
        "ms-1": {
          projected_finish: { baseline: "2027-02-01", scenario: "2027-02-05" },
          slip_days: { baseline: 0, scenario: 4 },
        },
      },
      notes: [],
    },
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  api.listScenarios.mockResolvedValue([]);
});

afterEach(cleanup);

function renderScenarios(role: Role) {
  return render(
    <Scenarios
      board={board()}
      user={user(role)}
      active
      onSessionLost={() => {}}
      onProposalCreated={() => {}}
    />,
  );
}

async function defineAndEvaluate() {
  fireEvent.click(screen.getByRole("button", { name: "+ Report a finish delay" }));
  fireEvent.change(screen.getByLabelText("Target for row 1"), {
    target: { value: "PC-14" },
  });
  fireEvent.click(screen.getByRole("button", { name: "pick a date" }));
  fireEvent.change(screen.getByLabelText("Date for row 1"), {
    target: { value: "2027-01-28" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Evaluate" }));
  await screen.findByText("Assumptions behind these dates");
}

describe("define step", () => {
  it("offers the four change kinds as distinct add buttons", () => {
    renderScenarios("planner");
    for (const label of [
      "+ Move a due/target date",
      "+ Report a finish delay",
      "+ Add effort",
      "+ Override remaining effort",
    ]) {
      screen.getByRole("button", { name: label });
    }
  });

  it("finish delay offers working days or a date picker, behind explicit Evaluate", async () => {
    api.evaluateWhatIf.mockResolvedValue(evaluation());
    renderScenarios("planner");
    await defineAndEvaluate();
    expect(api.evaluateWhatIf).toHaveBeenCalledWith({
      finish_delays: { "PC-14": { not_before: "2027-01-28" } },
    });
  });
});

describe("review step", () => {
  it("renders assumptions above the impact, then milestones, path, stories", async () => {
    api.evaluateWhatIf.mockResolvedValue(evaluation());
    renderScenarios("planner");
    await defineAndEvaluate();
    const review = screen.getByLabelText("Step 2: review impact");
    const text = review.textContent ?? "";
    const order = [
      "Assumptions behind these dates",
      "Milestones",
      "Dependency-only critical path",
      "Stories that move",
      "Exact field changes",
    ].map((needle) => text.indexOf(needle));
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    // The milestone move and the story delta render from the diff.
    expect(within(review).getAllByText("2027-02-05").length).toBeGreaterThan(0);
    within(review).getByText("+7d");
    // PC-15 entering the dependency-only critical path is called out.
    within(review).getByText("PC-15 enters");
  });

  it("warns when the board revision moved past the evaluation", async () => {
    api.evaluateWhatIf.mockResolvedValue(evaluation(2));
    renderScenarios("planner");
    await defineAndEvaluate();
    screen.getByText(/The program has changed since this evaluation/);
  });
});

describe("role-disabled actions", () => {
  it("viewer: evaluate allowed, save/propose disabled with the reason", async () => {
    api.evaluateWhatIf.mockResolvedValue(evaluation());
    renderScenarios("viewer");
    await defineAndEvaluate();
    expect(screen.getByRole("button", { name: "Save draft" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Propose" })).toHaveProperty("disabled", true);
    const reasons = screen.getAllByText(/Needs the planner role/);
    expect(reasons.length).toBeGreaterThanOrEqual(2);
    expect(reasons[0].textContent).toContain("server enforces the same rule");
  });

  it("planner: propose stays disabled until an evaluation exists, then enables", async () => {
    api.evaluateWhatIf.mockResolvedValue(evaluation());
    renderScenarios("planner");
    expect(screen.getByRole("button", { name: "Propose" })).toHaveProperty("disabled", true);
    await defineAndEvaluate();
    expect(screen.getByRole("button", { name: "Propose" })).toHaveProperty("disabled", false);
    expect(screen.getByRole("button", { name: "Save draft" })).toHaveProperty("disabled", false);
    expect(screen.queryByText(/Needs the planner role/)).toBeNull();
  });
});
