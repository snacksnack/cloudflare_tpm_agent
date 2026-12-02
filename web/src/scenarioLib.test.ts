// Pure-helper tests for the guided scenario/proposal workflow (RC1-719).

import { describe, expect, it } from "vitest";
import {
  evaluationAssumptions,
  evaluationScale,
  finishText,
  incompleteMilestones,
  milestoneMoves,
  roleAllows,
  roleGateReason,
  storyMoves,
} from "./scenarioLib";
import type { Evaluation, ScheduleRun } from "./types";

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function run(overrides: Partial<ScheduleRun> = {}): ScheduleRun {
  return {
    items: {},
    milestones: {},
    critical_path: { critical_keys: [], note: "", assumptions: [] },
    ...overrides,
  };
}

function runMilestone(
  overrides: Partial<ScheduleRun["milestones"][string]> = {},
): ScheduleRun["milestones"][string] {
  return {
    id: "ms-1",
    target_date: "2027-02-01",
    story_keys: [],
    completeness: "complete",
    reasons: [],
    assumptions: [],
    projected_finish: "2027-01-20",
    slip_days: 0,
    known_work_finish: null,
    known_work_is_lower_bound: false,
    ...overrides,
  };
}

function evaluation(overrides: Partial<Evaluation> = {}): Evaluation {
  return {
    as_of_date: "2026-12-01",
    state_revision: 3,
    changes: {},
    baseline: run(),
    scenario: run(),
    diff: { items: {}, milestones: {}, notes: [] },
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Role gates
// ---------------------------------------------------------------------------

describe("role gates", () => {
  it("mirror the server's ranking: viewer < planner < approver", () => {
    expect(roleAllows("viewer", "viewer")).toBe(true);
    expect(roleAllows("viewer", "planner")).toBe(false);
    expect(roleAllows("planner", "planner")).toBe(true);
    expect(roleAllows("planner", "approver")).toBe(false);
    expect(roleAllows("approver", "planner")).toBe(true);
    expect(roleAllows("approver", "approver")).toBe(true);
  });

  it("explain the gate and name the server as authoritative", () => {
    const reason = roleGateReason("approver", "planner");
    expect(reason).toContain("approver");
    expect(reason).toContain("planner");
    expect(reason).toContain("server enforces");
  });
});

// ---------------------------------------------------------------------------
// Assumptions above impact
// ---------------------------------------------------------------------------

describe("evaluationAssumptions", () => {
  it("aggregates item, milestone, and critical-path codes with sorted keys", () => {
    const scenario = run({
      items: {
        "PC-2": {
          finish_date: null,
          start_date: null,
          completeness: "assumption_dependent",
          reasons: [],
          assumptions: ["remaining_defaulted_to_estimate"],
        },
        "PC-1": {
          finish_date: null,
          start_date: null,
          completeness: "assumption_dependent",
          reasons: [],
          assumptions: ["remaining_defaulted_to_estimate", "upstream_assumption"],
        },
      },
      milestones: {
        "ms-1": runMilestone({ assumptions: ["upstream_assumption"] }),
      },
      critical_path: {
        critical_keys: [],
        note: "",
        assumptions: ["dependency_only_full_day_duration"],
      },
    });
    const lines = evaluationAssumptions(scenario);
    expect(lines.map((l) => l.code)).toEqual([
      "dependency_only_full_day_duration",
      "remaining_defaulted_to_estimate",
      "upstream_assumption",
    ]);
    expect(lines[1].keys).toEqual(["PC-1", "PC-2"]);
    expect(lines[2].keys).toEqual(["PC-1", "ms-1"]);
    // Critical-path assumptions carry no key.
    expect(lines[0].keys).toEqual([]);
  });

  it("falls back to the raw code for an unknown engine code", () => {
    const scenario = run({
      critical_path: { critical_keys: [], note: "", assumptions: ["new_code"] },
    });
    expect(evaluationAssumptions(scenario)[0].label).toBe("new code");
  });
});

describe("incompleteMilestones", () => {
  it("lists only incomplete forecasts, sorted", () => {
    const scenario = run({
      milestones: {
        "ms-2": runMilestone({ completeness: "incomplete" }),
        "ms-1": runMilestone({ completeness: "incomplete" }),
        "ms-3": runMilestone({ completeness: "assumption_dependent" }),
      },
    });
    expect(incompleteMilestones(scenario)).toEqual(["ms-1", "ms-2"]);
  });
});

// ---------------------------------------------------------------------------
// Milestone movement
// ---------------------------------------------------------------------------

describe("milestoneMoves", () => {
  it("keeps unmoved milestones in the list as 'no change'", () => {
    const ms = runMilestone();
    const ev = evaluation({
      baseline: run({ milestones: { "ms-1": ms } }),
      scenario: run({ milestones: { "ms-1": ms } }),
    });
    const rows = milestoneMoves(ev);
    expect(rows).toHaveLength(1);
    expect(rows[0].moved).toBe(false);
    expect(rows[0].lateAfter).toBe(false);
    expect(finishText(rows[0].after)).toBe("2027-01-20");
  });

  it("flags a late scenario and renders a lower bound with ≥", () => {
    const ev = evaluation({
      baseline: run({
        milestones: {
          "ms-1": runMilestone({
            completeness: "incomplete",
            projected_finish: null,
            slip_days: null,
            known_work_finish: "2027-03-04",
            known_work_is_lower_bound: true,
          }),
        },
      }),
      scenario: run({
        milestones: {
          "ms-1": runMilestone({
            completeness: "incomplete",
            projected_finish: null,
            slip_days: null,
            known_work_finish: "2027-03-10",
            known_work_is_lower_bound: true,
          }),
        },
      }),
      diff: {
        items: {},
        milestones: { "ms-1": { known_work_finish: { baseline: "2027-03-04", scenario: "2027-03-10" } } },
        notes: [],
      },
    });
    const [row] = milestoneMoves(ev);
    expect(row.moved).toBe(true);
    expect(finishText(row.before)).toBe("≥ 2027-03-04");
    expect(finishText(row.after)).toBe("≥ 2027-03-10");
    // Known work alone already misses the 2027-02-01 target: late state.
    expect(row.lateAfter).toBe(true);
    expect(row.after.lowerBound).toBe(true);
  });

  it("renders 'no forecast' when the engine has neither date", () => {
    expect(finishText({ date: null, lowerBound: false })).toBe("no forecast");
  });
});

// ---------------------------------------------------------------------------
// Story movement + scale
// ---------------------------------------------------------------------------

describe("storyMoves", () => {
  const ev = evaluation({
    baseline: run({
      items: {
        "PC-14": {
          start_date: "2027-01-04",
          finish_date: "2027-01-21",
          completeness: "complete",
          reasons: [],
          assumptions: [],
        },
      },
      critical_path: { critical_keys: ["PC-14"], note: "", assumptions: [] },
    }),
    scenario: run({
      items: {
        "PC-14": {
          start_date: "2027-01-04",
          finish_date: "2027-01-28",
          completeness: "complete",
          reasons: [],
          assumptions: [],
        },
      },
      critical_path: { critical_keys: ["PC-14"], note: "", assumptions: [] },
    }),
    diff: {
      items: {
        "PC-14": {
          finish_date: { baseline: "2027-01-21", scenario: "2027-01-28" },
          delta_calendar_days: 7,
        },
      } as unknown as Evaluation["diff"]["items"],
      milestones: {},
      notes: [],
    },
  });

  it("carries both runs' dates, the delta, and critical-path membership", () => {
    const [row] = storyMoves(ev);
    expect(row.key).toBe("PC-14");
    expect(row.deltaCalendarDays).toBe(7);
    expect(row.baseline.finish).toBe("2027-01-21");
    expect(row.scenario.finish).toBe("2027-01-28");
    expect(row.onCriticalPathAfter).toBe(true);
    // The exact-changes fields exclude the presentational delta.
    expect(Object.keys(row.fields)).toEqual(["finish_date"]);
  });

  it("builds one scale spanning both runs", () => {
    const scale = evaluationScale(ev);
    expect(scale).not.toBeNull();
    expect(scale!.min <= "2026-12-01").toBe(true);
    expect(scale!.max >= "2027-01-28").toBe(true);
  });

  it("returns no scale when nothing is dated", () => {
    expect(evaluationScale(evaluation())).toBeNull();
  });
});
