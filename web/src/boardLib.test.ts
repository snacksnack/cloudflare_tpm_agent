import { describe, expect, it } from "vitest";
import {
  attentionItems,
  attentionStoryKeys,
  calendarDaysBetween,
  describeEvent,
  groupActivity,
  milestoneState,
  programSummary,
  timelinePercent,
  timelineScale,
} from "./boardLib";
import type {
  BoardData,
  BoardStory,
  HistoryEvent,
  MilestoneForecast,
} from "./types";

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function milestone(overrides: Partial<MilestoneForecast>): MilestoneForecast {
  return {
    id: "M1",
    name: "Launch",
    epic_keys: ["PC-1"],
    target_date: "2027-01-29",
    story_keys: ["PC-12", "PC-14"],
    completeness: "complete",
    reasons: [],
    assumptions: [],
    projected_finish: "2027-01-20",
    slip_days: -9,
    known_work_finish: null,
    known_work_is_lower_bound: false,
    ...overrides,
  };
}

function story(overrides: Partial<BoardStory> & { key: string }): BoardStory {
  return {
    title: "A story",
    status: "in_progress",
    assignee_id: "u1",
    assignee_name: "Marcus Webb",
    priority: null,
    labels: [],
    estimate_days: 3,
    due_date: null,
    sprint_id: null,
    blockers: [],
    dependents: [],
    unresolved_blockers: [],
    forecast: {
      start_date: "2026-12-01",
      finish_date: "2026-12-10",
      completeness: "complete",
      reasons: [],
      assumptions: [],
      remaining_minutes: 960,
      remaining_source: "estimate_default",
      overdue_at_as_of: false,
      forecast_beyond_due: false,
      on_critical_path: false,
      slack_days: 5,
    },
    ...overrides,
  };
}

function board(overrides: Partial<BoardData>): BoardData {
  return {
    as_of_date: "2026-12-01",
    state_revision: 1,
    epics: [],
    milestones: [],
    critical_path: { critical_keys: [], assumptions: [], note: "" },
    overcommitment: [],
    unknown_work_by_assignee: {},
    cycles: [],
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Milestone status vocabulary
// ---------------------------------------------------------------------------

describe("milestoneState", () => {
  it("full forecast at or before target is on track (early included)", () => {
    expect(milestoneState(milestone({ slip_days: -9 }))).toBe("on_track");
    expect(milestoneState(milestone({ slip_days: 0 }))).toBe("on_track");
  });

  it("full forecast past target is late", () => {
    expect(milestoneState(milestone({ slip_days: 7 }))).toBe("late");
  });

  it("assumption-dependent forecasts use the same slip rule", () => {
    expect(
      milestoneState(
        milestone({ completeness: "assumption_dependent", slip_days: 7 }),
      ),
    ).toBe("late");
  });

  it("incomplete with known work inside the target is unknown, not late", () => {
    expect(
      milestoneState(
        milestone({
          completeness: "incomplete",
          projected_finish: null,
          slip_days: null,
          known_work_finish: "2027-01-10",
          known_work_is_lower_bound: true,
        }),
      ),
    ).toBe("unknown");
  });

  it("incomplete with known work already past target is late-more-unknown", () => {
    expect(
      milestoneState(
        milestone({
          completeness: "incomplete",
          projected_finish: null,
          slip_days: null,
          known_work_finish: "2027-02-04",
          known_work_is_lower_bound: true,
        }),
      ),
    ).toBe("late_more_unknown");
  });

  it("no target, or no slip from the engine, is unknown - never implied on track", () => {
    expect(
      milestoneState(milestone({ target_date: null, slip_days: null })),
    ).toBe("unknown");
    expect(
      milestoneState(
        milestone({
          completeness: "incomplete",
          target_date: null,
          projected_finish: null,
          slip_days: null,
          known_work_finish: "2027-02-04",
        }),
      ),
    ).toBe("unknown");
  });
});

describe("calendarDaysBetween", () => {
  it("counts calendar days between payload dates", () => {
    expect(calendarDaysBetween("2027-01-12", "2027-01-21")).toBe(9);
    expect(calendarDaysBetween("2027-01-21", "2027-01-12")).toBe(-9);
  });
});

// ---------------------------------------------------------------------------
// Needs attention
// ---------------------------------------------------------------------------

describe("attentionItems", () => {
  const data = board({
    milestones: [
      milestone({ id: "M1", story_keys: ["PC-14"] }),
      milestone({ id: "M2", story_keys: ["PC-23", "PC-41"] }),
    ],
    epics: [
      {
        key: "PC-1",
        name: "Telemetry",
        goal: "",
        status: "active",
        owner_id: null,
        owner_name: null,
        target_date: null,
        rollup: {
          stories_total: 3,
          status_counts: {},
          percent_complete: 0,
          unestimated_count: 1,
          incomplete_forecasts: 1,
        },
        stories: [
          story({
            key: "PC-14",
            due_date: "2027-01-12",
            forecast: {
              ...story({ key: "x" }).forecast,
              finish_date: "2027-01-21",
              forecast_beyond_due: true,
            },
          }),
          story({
            key: "PC-41",
            assignee_name: "Elena S.",
            estimate_days: null,
            forecast: {
              ...story({ key: "x" }).forecast,
              finish_date: null,
              completeness: "incomplete",
              reasons: ["missing_remaining_effort"],
            },
          }),
          // Downstream shadow of PC-41's gap: excluded from the gap list.
          story({
            key: "PC-42",
            forecast: {
              ...story({ key: "x" }).forecast,
              finish_date: null,
              completeness: "incomplete",
              reasons: ["upstream_forecast_incomplete"],
            },
          }),
        ],
      },
    ],
    overcommitment: [
      {
        assignee: "Marcus Webb",
        unfinished: [{ key: "PC-14", remaining_minutes: 960 }],
        remaining_minutes_total: 2160,
      },
    ],
  });

  it("separates delivery risks from data gaps", () => {
    const { risks, gaps } = attentionItems(data);
    expect(risks.map((r) => r.text)).toEqual([
      "Overcommitted: 4.5d of remaining work won't fit the capacity calendar",
      "PC-14 forecast 9d past due",
    ]);
    expect(gaps).toHaveLength(1);
    expect(gaps[0].text).toBe("remaining effort unknown");
    expect(gaps[0].storyKeys).toEqual(["PC-41"]);
    expect(gaps[0].owners).toEqual(["Elena S."]);
  });

  it("maps affected stories onto the milestones they hit", () => {
    const { risks, gaps } = attentionItems(data);
    expect(risks[0].milestoneIds).toEqual(["M1"]); // via PC-14
    expect(risks[1].milestoneIds).toEqual(["M1"]);
    expect(gaps[0].milestoneIds).toEqual(["M2"]); // via PC-41
  });

  it("attentionStoryKeys unions both lists", () => {
    expect([...attentionStoryKeys(data)].sort()).toEqual(["PC-14", "PC-41"]);
  });

  it("done stories never raise attention items", () => {
    const quiet = board({
      epics: [
        {
          ...data.epics[0],
          stories: [
            story({
              key: "PC-9",
              status: "done",
              estimate_days: null,
              forecast: {
                ...story({ key: "x" }).forecast,
                finish_date: null,
                overdue_at_as_of: true,
                reasons: ["missing_remaining_effort"],
              },
            }),
          ],
        },
      ],
    });
    const { risks, gaps } = attentionItems(quiet);
    expect(risks).toEqual([]);
    expect(gaps).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// Program summary
// ---------------------------------------------------------------------------

describe("programSummary", () => {
  it("counts epics, milestones, and milestone states deterministically", () => {
    const data = board({
      epics: Array.from({ length: 5 }, (_, i) => ({
        key: `PC-${i + 1}`,
        name: "E",
        goal: "",
        status: "active",
        owner_id: null,
        owner_name: null,
        target_date: null,
        rollup: {
          stories_total: 0,
          status_counts: {},
          percent_complete: 0,
          unestimated_count: 0,
          incomplete_forecasts: 0,
        },
        stories: [],
      })),
      milestones: [
        milestone({ id: "M1", slip_days: 7 }),
        milestone({
          id: "M2",
          completeness: "incomplete",
          projected_finish: null,
          slip_days: null,
        }),
        milestone({ id: "M3", slip_days: -7 }),
      ],
    });
    expect(programSummary(data)).toBe(
      "5 epics toward 3 milestones: 1 late, 1 unknown, 1 on track.",
    );
  });
});

// ---------------------------------------------------------------------------
// Timeline scale
// ---------------------------------------------------------------------------

describe("timelineScale", () => {
  it("spans every drawn date with margin and emits month ticks", () => {
    const data = board({
      epics: [
        {
          key: "PC-1",
          name: "E",
          goal: "",
          status: "active",
          owner_id: null,
          owner_name: null,
          target_date: null,
          rollup: {
            stories_total: 1,
            status_counts: {},
            percent_complete: 0,
            unestimated_count: 0,
            incomplete_forecasts: 0,
          },
          stories: [
            story({
              key: "PC-12",
              due_date: "2027-02-10",
              forecast: {
                ...story({ key: "x" }).forecast,
                start_date: "2026-12-05",
                finish_date: "2027-01-20",
              },
            }),
          ],
        },
      ],
      milestones: [milestone({ target_date: "2027-03-26", projected_finish: null, slip_days: null, completeness: "incomplete" })],
    });
    const scale = timelineScale(data);
    expect(scale).not.toBeNull();
    expect(scale!.min < "2026-12-01").toBe(true);
    expect(scale!.max > "2027-03-26").toBe(true);
    // Window includes the as-of date (2026-12-01) minus margin, so the
    // first month boundary inside it is Dec 1.
    expect(scale!.ticks.map((t) => t.label)).toEqual([
      "Dec",
      "Jan",
      "Feb",
      "Mar",
    ]);
    // Percent is clamped and monotonic.
    expect(timelinePercent(scale!, scale!.min)).toBe(0);
    expect(timelinePercent(scale!, scale!.max)).toBe(100);
    expect(timelinePercent(scale!, "2026-11-01")).toBe(0);
  });

  it("returns null when nothing has a date to draw", () => {
    expect(timelineScale(board({}))).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Readable activity
// ---------------------------------------------------------------------------

function event(overrides: Partial<HistoryEvent> & { id: number }): HistoryEvent {
  return {
    entity_key: "PC-21",
    event_type: "status_changed",
    field: "status",
    old_value: "in_progress",
    new_value: "in_review",
    actor_id: "u2",
    actor_name: "Dev Patel",
    occurred_at: "2026-12-01T16:42:00Z",
    ...overrides,
  };
}

describe("describeEvent", () => {
  it("renders common event types as sentences", () => {
    expect(describeEvent(event({ id: 1 }))).toBe(
      "PC-21 moved to In review · Dev Patel",
    );
    expect(
      describeEvent(
        event({
          id: 2,
          event_type: "due_date_changed",
          field: "due_date",
          old_value: "2027-01-20",
          new_value: "2027-01-15",
        }),
      ),
    ).toBe("PC-21 due date 2027-01-20 → 2027-01-15 · Dev Patel");
    expect(
      describeEvent(
        event({
          id: 4,
          event_type: "sprint_changed",
          field: "sprint_id",
          old_value: "sprint-22",
          new_value: "sprint-23",
        }),
      ),
    ).toBe("PC-21 sprint sprint-22 → sprint-23 · Dev Patel");
    expect(
      describeEvent(
        event({
          id: 3,
          entity_key: "PRP-1",
          event_type: "proposal_applied",
          field: null,
          old_value: null,
          new_value: JSON.stringify({ mutations_applied: 2 }),
        }),
      ),
    ).toBe("Proposal PRP-1 applied · 2 changes · approved by Dev Patel");
  });

  it("renders a null old estimate as 'none', not 'noned'", () => {
    expect(
      describeEvent(
        event({
          id: 5,
          entity_key: "PC-40",
          event_type: "estimate_changed",
          field: "estimate_days",
          old_value: null,
          new_value: "4",
          actor_name: "Jonah Kim",
        }),
      ),
    ).toBe("PC-40 estimate none → 4d · Jonah Kim");
  });

  it("falls back verbatim for unknown event types - shown, never hidden", () => {
    expect(
      describeEvent(event({ id: 4, event_type: "mystery_event" })),
    ).toBe("PC-21 mystery event · Dev Patel");
  });
});

describe("groupActivity", () => {
  it("folds same-instant, same-actor events under their proposal_applied headline", () => {
    const apply = event({
      id: 10,
      entity_key: "PRP-1",
      event_type: "proposal_applied",
      occurred_at: "2026-12-01T14:05:00Z",
      actor_id: "approver",
      new_value: JSON.stringify({ mutations_applied: 2 }),
    });
    const mutation1 = event({
      id: 9,
      event_type: "due_date_changed",
      occurred_at: "2026-12-01T14:05:00Z",
      actor_id: "approver",
    });
    const mutation2 = event({
      id: 8,
      event_type: "estimate_changed",
      occurred_at: "2026-12-01T14:05:00Z",
      actor_id: "approver",
    });
    const unrelated = event({ id: 11, occurred_at: "2026-12-01T16:42:00Z" });

    const groups = groupActivity([unrelated, apply, mutation1, mutation2]);
    expect(groups.map((g) => g.headline.id)).toEqual([11, 10]);
    expect(groups[1].folded.map((e) => e.id)).toEqual([9, 8]);
  });

  it("does not fold events by other actors or at other instants", () => {
    const apply = event({
      id: 10,
      entity_key: "PRP-1",
      event_type: "proposal_applied",
      occurred_at: "2026-12-01T14:05:00Z",
      actor_id: "approver",
    });
    const otherActor = event({
      id: 9,
      occurred_at: "2026-12-01T14:05:00Z",
      actor_id: "someone-else",
    });
    const groups = groupActivity([apply, otherActor]);
    expect(groups).toHaveLength(2);
    expect(groups[0].folded).toEqual([]);
  });
});
