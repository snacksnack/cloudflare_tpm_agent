import { describe, expect, it } from "vitest";
import {
  buildEvidenceView,
  formatLongDate,
  formatShortDate,
  provenanceTag,
  type BeforeAfterView,
  type CriticalPathView,
  type DependenciesView,
  type EpicComparisonView,
  type MilestoneForecastsView,
  type StoryFactsView,
} from "./evidenceLib";
import type { ChatResponse } from "./types";

// ---------------------------------------------------------------------------
// Date formatting (UI-only; never applied to narrated prose)
// ---------------------------------------------------------------------------

describe("formatShortDate", () => {
  it("omits the year when it matches the as-of year", () => {
    expect(formatShortDate("2026-12-17", "2026-12-01")).toBe("Dec 17");
  });

  it("states the year when it differs from the as-of year", () => {
    expect(formatShortDate("2027-01-21", "2026-12-01")).toBe("Jan 21, 2027");
  });

  it("states the year when no as-of is given", () => {
    expect(formatShortDate("2027-02-05")).toBe("Feb 5, 2027");
  });

  it("returns a non-ISO value verbatim rather than guessing", () => {
    expect(formatShortDate("next week", "2026-12-01")).toBe("next week");
    expect(formatShortDate("2026-13-01")).toBe("2026-13-01");
  });
});

describe("formatLongDate", () => {
  it("always includes the year", () => {
    expect(formatLongDate("2026-12-01")).toBe("Dec 1, 2026");
  });
});

// ---------------------------------------------------------------------------
// Provenance: exactly one narrator tag per answer
// ---------------------------------------------------------------------------

function meta(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    answer: "x",
    intent: "entity_status",
    grounded: true,
    citations: ["PC-1"],
    evidence: {},
    clarification: null,
    refusal: null,
    context: {},
    as_of_date: "2026-12-01",
    state_revision: 1,
    model: { narrator: "deterministic", model: null, gateway: null },
    ...overrides,
  };
}

describe("provenanceTag", () => {
  it("labels deterministic answers computed", () => {
    expect(provenanceTag(meta())).toEqual({ label: "computed", kind: "computed" });
  });

  it("labels model answers computed + AI-explained with the model id (RC1-726)", () => {
    const tag = provenanceTag(
      meta({
        model: {
          narrator: "workers-ai",
          model: "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
          gateway: "program-copilot",
        },
      }),
    );
    expect(tag.kind).toBe("model");
    expect(tag.label).toContain("computed · AI-explained");
    expect(tag.label).toContain("llama-3.3");
  });

  it("refusals, clarifications, and ungrounded answers keep their states", () => {
    expect(provenanceTag(meta({ refusal: { reason: "no" } })).kind).toBe("refused");
    expect(
      provenanceTag(meta({ clarification: { question: "?" } })).kind,
    ).toBe("clarification");
    expect(provenanceTag(meta({ grounded: false })).kind).toBe("ungrounded");
  });
});

// ---------------------------------------------------------------------------
// View classification per question type
// ---------------------------------------------------------------------------

const STORY_ENTITY = {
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
  direct_dependents: [{ key: "PC-24", title: "Edge config", status: "backlog" }],
};

describe("buildEvidenceView", () => {
  it("builds story facts from an entity_status payload", () => {
    const view = buildEvidenceView({
      intent: "entity_status",
      evidence: STORY_ENTITY,
    }) as StoryFactsView;
    expect(view.kind).toBe("story_facts");
    expect(view.storyKey).toBe("PC-23");
    expect(view.assigneeName).toBe("Marcus Webb");
    expect(view.directBlockers).toEqual([
      { key: "PC-21", title: "Token bucket", status: "done" },
    ]);
    expect(view.forecast).toBeNull();
  });

  it("unwraps the fuzzy-lookup {match, entity} shape", () => {
    const view = buildEvidenceView({
      intent: "lookup",
      evidence: { match: { key: "PC-23", score: 7 }, entity: STORY_ENTITY },
    }) as StoryFactsView;
    expect(view.kind).toBe("story_facts");
    expect(view.storyKey).toBe("PC-23");
  });

  it("builds story facts with forecast and caveats from a timeline payload", () => {
    const view = buildEvidenceView({
      intent: "timeline",
      evidence: {
        story: STORY_ENTITY,
        elapsed_working_days_since_start: 7,
        forecast: {
          start_date: "2026-12-02",
          finish_date: null,
          completeness: "incomplete",
          reasons: ["missing_remaining_effort"],
          assumptions: [],
        },
      },
    }) as StoryFactsView;
    expect(view.kind).toBe("story_facts");
    expect(view.elapsedWorkingDays).toBe(7);
    expect(view.forecast?.completeness).toBe("incomplete");
    expect(view.forecast?.reasons).toEqual(["missing_remaining_effort"]);
  });

  it("builds the epic comparison from a program overview, in store order", () => {
    const epic = (key: string) => ({
      key,
      name: `Epic ${key}`,
      status: "in_progress",
      target_date: "2027-01-29",
      owner: "priya",
      rollup: {
        stories_total: 13,
        status_counts: { done: 8, in_progress: 2, blocked: 1, backlog: 2, in_review: 0 },
        percent_complete: 61.5,
        unestimated_count: 1,
      },
    });
    const view = buildEvidenceView({
      intent: "program_status",
      evidence: { meta: {}, epics: [epic("PC-1"), epic("PC-2")] },
    }) as EpicComparisonView;
    expect(view.kind).toBe("epic_comparison");
    expect(view.rows.map((r) => r.key)).toEqual(["PC-1", "PC-2"]);
    expect(view.rows[0]).toMatchObject({
      done: 8,
      total: 13,
      inProgress: 2,
      blocked: 1,
      unestimated: 1,
      percentComplete: 61.5,
    });
  });

  it("builds a one-row epic comparison from a single epic entity", () => {
    const view = buildEvidenceView({
      intent: "entity_status",
      evidence: {
        kind: "epic",
        key: "PC-2",
        name: "Edge Rate Limiting",
        status: "in_progress",
        owner_name: "Dev Patel",
        target_date: "2027-02-26",
        rollup: {
          stories_total: 11,
          status_counts: { done: 4, in_progress: 3, blocked: 1 },
          percent_complete: 36.4,
          unestimated_count: 2,
        },
      },
    }) as EpicComparisonView;
    expect(view.kind).toBe("epic_comparison");
    expect(view.rows).toHaveLength(1);
    expect(view.rows[0].owner).toBe("Dev Patel");
  });

  it("builds the dependency chain with depths and unresolved keys", () => {
    const view = buildEvidenceView({
      intent: "dependencies",
      evidence: {
        key: "PC-24",
        direction: "both",
        transitive: true,
        blockers: {
          nodes: [
            {
              key: "PC-23",
              title: "Per-tenant quotas",
              status: "in_progress",
              assignee: "marcus",
              epic_key: "PC-2",
              due_date: "2026-11-20",
              depth: 1,
            },
            {
              key: "PC-21",
              title: "Token bucket",
              status: "done",
              assignee: "dev",
              epic_key: "PC-2",
              due_date: null,
              depth: 2,
            },
          ],
          edges: [],
          unresolved: ["PC-23"],
        },
        dependents: { nodes: [], edges: [], unresolved: [] },
      },
    }) as DependenciesView;
    expect(view.kind).toBe("dependencies");
    expect(view.blockers?.nodes.map((n) => [n.key, n.depth])).toEqual([
      ["PC-23", 1],
      ["PC-21", 2],
    ]);
    expect(view.blockers?.unresolved).toEqual(["PC-23"]);
    expect(view.dependents?.nodes).toEqual([]);
  });

  it("builds before/after rows with calendar-day moves and lower bounds", () => {
    const view = buildEvidenceView({
      intent: "whatif",
      evidence: {
        as_of_date: "2026-12-01",
        state_revision: 5,
        changes: { finish_delays: { "PC-23": { working_days: 5 } } },
        diff: {
          items: {
            "PC-23": {
              finish_date: { baseline: "2027-01-21", scenario: "2027-01-28" },
              delta_calendar_days: 7,
            },
          },
          milestones: {
            "telemetry-ga": {
              projected_finish: { baseline: "2027-02-05", scenario: "2027-02-10" },
              slip_days: { baseline: 5, scenario: 10 },
            },
            "march-launch": {
              known_work_finish: { baseline: "2027-03-04", scenario: "2027-03-10" },
            },
          },
          notes: [
            { code: "capacity", key: "PC-23", detail: "capacity grows" },
          ],
        },
        scenario_items_changed: {},
        milestones_after_change: {},
      },
    }) as BeforeAfterView;
    expect(view.kind).toBe("before_after");
    expect(view.absorbed).toBe(false);
    expect(view.changeLines).toEqual([
      "PC-23: finish delayed 5 working days",
    ]);

    const telemetry = view.milestoneRows.find((r) => r.key === "telemetry-ga")!;
    expect(telemetry.primary?.label).toBe("projected finish");
    expect(telemetry.moveDays).toBe(5); // calendar days between the two payload dates
    expect(telemetry.secondary.map((f) => f.label)).toEqual([
      "slip vs target (days)",
    ]);

    const march = view.milestoneRows.find((r) => r.key === "march-launch")!;
    expect(march.primary?.lowerBound).toBe(true);
    expect(march.moveDays).toBe(6);

    const story = view.storyRows[0];
    expect(story.key).toBe("PC-23");
    expect(story.moveDays).toBe(7);
    expect(view.notes[0].detail).toBe("capacity grows");
  });

  it("marks an empty diff as absorbed", () => {
    const view = buildEvidenceView({
      intent: "whatif",
      evidence: {
        changes: { finish_delays: { "PC-23": { working_days: 2 } } },
        diff: { items: {}, milestones: {}, notes: [] },
      },
    }) as BeforeAfterView;
    expect(view.absorbed).toBe(true);
  });

  it("carries the created proposal on propose answers", () => {
    const view = buildEvidenceView({
      intent: "propose",
      evidence: {
        changes: {},
        diff: { items: {}, milestones: {}, notes: [] },
        proposal: {
          id: "PRP-9",
          title: "Chat proposal",
          status: "open",
          base_revision: 5,
        },
      },
    }) as BeforeAfterView;
    expect(view.proposal).toEqual({
      id: "PRP-9",
      title: "Chat proposal",
      status: "open",
      baseRevision: 5,
    });
  });

  it("builds milestone forecasts preserving incomplete and lower-bound caveats", () => {
    const view = buildEvidenceView({
      intent: "forecast",
      evidence: {
        as_of_date: "2026-12-01",
        overcommitment: [],
        milestones: {
          "telemetry-ga": {
            target_date: "2027-01-29",
            projected_finish: "2027-02-05",
            slip_days: 7,
            completeness: "assumption_dependent",
            assumptions: ["remaining_defaulted_to_estimate"],
            reasons: [],
            known_work_finish: null,
            known_work_is_lower_bound: false,
          },
          "march-launch": {
            target_date: "2027-03-12",
            projected_finish: null,
            slip_days: null,
            completeness: "incomplete",
            assumptions: [],
            reasons: [
              { code: "missing_remaining_effort", story_keys: ["PC-26"] },
            ],
            known_work_finish: "2027-03-04",
            known_work_is_lower_bound: true,
          },
        },
      },
    }) as MilestoneForecastsView;
    expect(view.kind).toBe("milestone_forecasts");
    const launch = view.rows.find((r) => r.id === "march-launch")!;
    expect(launch.state).toBe("unknown");
    expect(launch.projectedFinish).toBeNull();
    expect(launch.lowerBound).toBe(true);
    expect(launch.reasons[0]).toEqual({
      code: "missing_remaining_effort",
      storyKeys: ["PC-26"],
    });
    const telemetry = view.rows.find((r) => r.id === "telemetry-ga")!;
    expect(telemetry.state).toBe("late");
    expect(telemetry.slipDays).toBe(7);
  });

  it("builds the critical path with slack and the engine note verbatim", () => {
    const view = buildEvidenceView({
      intent: "critical_path",
      evidence: {
        as_of_date: "2026-12-01",
        critical_path: {
          critical_keys: ["PC-12", "PC-14", "PC-15"],
          note: "Dependency-only computation; shared capacity is ignored.",
          assumptions: ["dependency_only_full_day_duration"],
          items: {
            "PC-12": { key: "PC-12", slack_days: 0, completeness: "complete" },
            "PC-23": { key: "PC-23", slack_days: 3, completeness: "complete" },
            "PC-26": { key: "PC-26", slack_days: null, completeness: "incomplete" },
          },
        },
      },
    }) as CriticalPathView;
    expect(view.kind).toBe("critical_path");
    expect(view.keys).toEqual(["PC-12", "PC-14", "PC-15"]);
    expect(view.note).toContain("Dependency-only");
    expect(view.slack).toEqual([{ key: "PC-23", slackDays: 3 }]);
    expect(view.noDuration).toEqual(["PC-26"]);
  });

  // --- fallback: unknown shapes stay on the readable fact tree -------------

  it("returns null for intents without a dedicated view", () => {
    expect(
      buildEvidenceView({ intent: "risks", evidence: { unestimated: [] } }),
    ).toBeNull();
    expect(
      buildEvidenceView({ intent: "history", evidence: { events: [] } }),
    ).toBeNull();
  });

  it("returns null when the evidence does not match the intent's shape", () => {
    // entity_status over a milestone payload has no dedicated view.
    expect(
      buildEvidenceView({
        intent: "entity_status",
        evidence: { kind: "milestone", id: "telemetry-ga", epics: [] },
      }),
    ).toBeNull();
    // A diff whose fields are not {baseline, scenario} records.
    expect(
      buildEvidenceView({
        intent: "whatif",
        evidence: {
          diff: { items: { "PC-1": { finish_date: "2027-01-01" } }, milestones: {} },
        },
      }),
    ).toBeNull();
    // Milestones carrying an unknown completeness value.
    expect(
      buildEvidenceView({
        intent: "forecast",
        evidence: {
          milestones: { m1: { completeness: "novel_value", reasons: [] } },
        },
      }),
    ).toBeNull();
    expect(buildEvidenceView({ intent: "program_status", evidence: {} })).toBeNull();
  });
});
