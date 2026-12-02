// @vitest-environment jsdom
//
// Board rendering regressions (RC1-718): the four milestone states render
// as words (never color alone), incomplete forecasts never show a finish
// date, and epics collapse/expand with quiet stories behind a disclosure.
//
// The seeded demo program deliberately keeps every milestone incomplete
// (PRD C9 imperfections), so the complete-forecast states are pinned here
// with crafted payloads while the incomplete states are also verified live
// in the browser.

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Board from "./Board";
import type { BoardData, BoardStory, MilestoneForecast } from "./types";

vi.mock("./api", () => ({
  ApiError: class extends Error {},
  fetchHistory: vi.fn(() => Promise.resolve({ events: [] })),
}));

function milestone(overrides: Partial<MilestoneForecast>): MilestoneForecast {
  return {
    id: "M1",
    name: "Telemetry GA",
    epic_keys: ["PC-1"],
    target_date: "2027-01-29",
    story_keys: ["PC-12"],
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

function epic(key: string, stories: BoardStory[]) {
  return {
    key,
    name: `Epic ${key}`,
    goal: "",
    status: "active",
    owner_id: null,
    owner_name: "Priya Raman",
    target_date: "2027-01-29",
    rollup: {
      stories_total: stories.length,
      status_counts: {
        done: stories.filter((s) => s.status === "done").length,
      },
      percent_complete: 0,
      unestimated_count: 0,
      incomplete_forecasts: 0,
    },
    stories,
  };
}

function boardData(overrides: Partial<BoardData>): BoardData {
  return {
    as_of_date: "2026-12-01",
    state_revision: 7,
    epics: [],
    milestones: [],
    critical_path: { critical_keys: [], assumptions: [], note: "" },
    overcommitment: [],
    unknown_work_by_assignee: {},
    cycles: [],
    ...overrides,
  };
}

function renderBoard(data: BoardData) {
  return render(
    <Board
      board={data}
      boardError={null}
      onRefresh={() => {}}
      onSessionLost={() => {}}
      active={false}
    />,
  );
}

afterEach(cleanup);

describe("milestone states", () => {
  it("renders all four state words from engine fields", () => {
    renderBoard(
      boardData({
        milestones: [
          milestone({ id: "M1", slip_days: -9 }),
          milestone({ id: "M2", name: "March Launch", slip_days: 7 }),
          milestone({
            id: "M3",
            name: "Compliance Audit",
            completeness: "incomplete",
            projected_finish: null,
            slip_days: null,
            known_work_finish: "2027-01-10",
            known_work_is_lower_bound: true,
            reasons: [{ code: "missing_remaining_effort", story_keys: ["PC-9"] }],
          }),
          milestone({
            id: "M4",
            name: "Beta",
            completeness: "incomplete",
            projected_finish: null,
            slip_days: null,
            known_work_finish: "2027-02-04",
            known_work_is_lower_bound: true,
          }),
        ],
      }),
    );
    // Target the state element itself: the legend line repeats the words.
    const states = [...document.querySelectorAll(".milestone-state")].map(
      (el) => el.textContent,
    );
    expect(states).toEqual([
      "On track",
      "Late",
      "Unknown",
      "Late, more unknown",
    ]);
  });

  it("an incomplete milestone shows a labeled lower bound, never a finish date", () => {
    renderBoard(
      boardData({
        milestones: [
          milestone({
            id: "M3",
            completeness: "incomplete",
            projected_finish: null,
            slip_days: null,
            known_work_finish: "2027-01-10",
            known_work_is_lower_bound: true,
          }),
        ],
      }),
    );
    expect(screen.getByText("not available")).toBeTruthy();
    expect(
      screen.getByText("≥ 2027-01-10, from known work only"),
    ).toBeTruthy();
  });

  it("a complete forecast shows the projected date with its slip delta", () => {
    renderBoard(
      boardData({
        milestones: [milestone({ id: "M2", slip_days: 7 })],
      }),
    );
    expect(screen.getByText("2027-01-20")).toBeTruthy();
    expect(screen.getByText("+7d")).toBeTruthy();
  });
});

describe("epic collapse", () => {
  const data = boardData({
    epics: [
      // Attention epic: PC-14 forecast past due -> expanded by default.
      epic("PC-1", [
        story({
          key: "PC-14",
          title: "Metrics schema v2",
          due_date: "2027-01-12",
          forecast: {
            ...story({ key: "x" }).forecast,
            finish_date: "2027-01-21",
            forecast_beyond_due: true,
          },
        }),
        story({ key: "PC-15", title: "Quiet story" }),
      ]),
      // Quiet epic -> collapsed by default.
      epic("PC-3", [story({ key: "PC-31", title: "Calm work" })]),
    ],
    milestones: [milestone({ story_keys: ["PC-14"] })],
  });

  it("expands attention epics, collapses quiet ones, and discloses quiet stories", () => {
    renderBoard(data);
    // Attention epic is open: its risky story is visible, quiet one folded.
    expect(screen.getByText(/Metrics schema v2/)).toBeTruthy();
    expect(screen.queryByText(/Quiet story/)).toBeNull();
    fireEvent.click(screen.getByText(/1 more story, no attention items/));
    expect(screen.getByText(/Quiet story/)).toBeTruthy();

    // Quiet epic is collapsed until toggled.
    expect(screen.queryByText(/Calm work/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /PC-3 · Epic PC-3/ }));
    expect(screen.getByText(/Calm work/)).toBeTruthy();
  });

  it("the table view shows every story of an expanded epic", () => {
    renderBoard(data);
    fireEvent.click(screen.getByRole("button", { name: "table" }));
    // The attention epic is already expanded: all its stories are rows.
    expect(screen.getByText(/Quiet story/)).toBeTruthy();
    // Collapse state carries across views; expanding reveals the rest.
    expect(screen.queryByText(/Calm work/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /PC-3 · Epic PC-3/ }));
    expect(screen.getByText(/Calm work/)).toBeTruthy();
  });
});

describe("copilot-cited records (RC1-720)", () => {
  const data = boardData({
    epics: [
      epic("PC-1", [
        story({ key: "PC-12", title: "Cited story" }),
        story({ key: "PC-13", title: "Bystander story" }),
      ]),
    ],
  });

  function renderWithCited(cited: Set<string>) {
    return render(
      <Board
        board={data}
        boardError={null}
        onRefresh={() => {}}
        onSessionLost={() => {}}
        active={false}
        citedKeys={cited}
      />,
    );
  }

  it("marks cited rows, keeps them out of the fold, and counts them on collapsed epics", () => {
    renderWithCited(new Set(["PC-12"]));
    // No attention items, so the epic starts collapsed: the summary line
    // still says a cited story is inside.
    expect(screen.getByText(/1 cited/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /PC-1 · Epic PC-1/ }));
    // The cited story is spotlighted with its marker; the bystander is
    // behind the quiet-stories disclosure, not silently dropped.
    expect(screen.getByText(/Cited story/)).toBeTruthy();
    expect(screen.getByText(/◆ cited/)).toBeTruthy();
    expect(screen.queryByText(/Bystander story/)).toBeNull();
    fireEvent.click(screen.getByText(/1 more story, no attention items/));
    expect(screen.getByText(/Bystander story/)).toBeTruthy();
  });

  it("renders no marker when the selected answer cites nothing", () => {
    renderWithCited(new Set());
    expect(screen.queryByText(/cited/)).toBeNull();
  });
});
