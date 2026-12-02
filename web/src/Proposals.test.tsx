// @vitest-environment jsdom
//
// Proposal review (RC1-719): decision controls disabled with the reason for
// non-approvers (server stays authoritative), stale proposals pre-flagged,
// and the apply explainer naming the revision check and mutation count.

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Proposals from "./Proposals";
import type { Proposal, Role, User } from "./types";

const api = vi.hoisted(() => ({
  listProposals: vi.fn(),
  fetchProposal: vi.fn(),
  fetchHistory: vi.fn(),
  applyProposal: vi.fn(),
  rejectProposal: vi.fn(),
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

function proposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    id: "PRP-1",
    scenario_id: "SCN-1",
    title: "Slip PC-14 a week",
    status: "open",
    created_by: "demo-planner",
    created_at: "2026-12-01T10:00:00Z",
    decided_by: null,
    decided_at: null,
    decision_note: null,
    changes: { finish_delays: { "PC-14": { not_before: "2027-01-28" } } },
    impact: {
      as_of_date: "2026-12-01",
      state_revision: 1,
      diff: {
        items: {},
        milestones: {
          "ms-1": {
            projected_finish: { baseline: "2027-02-01", scenario: "2027-02-05" },
            slip_days: { baseline: 0, scenario: 4 },
          },
        },
        notes: [],
      },
      critical_path: { baseline: ["PC-14"], scenario: ["PC-14", "PC-15"] },
    },
    base_revision: 1,
    mutations: [
      { op: "set_finish_not_before", story_key: "PC-14", from: null, to: "2027-01-28" },
    ],
    apply_id: null,
    applied_at: null,
    apply_result: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  api.listProposals.mockResolvedValue([proposal()]);
  api.fetchProposal.mockResolvedValue(proposal());
  api.fetchHistory.mockResolvedValue({ events: [] });
});

afterEach(cleanup);

function renderProposals(role: Role, currentRevision = 1) {
  return render(
    <Proposals
      user={user(role)}
      active
      currentRevision={currentRevision}
      selectedId="PRP-1"
      onSelect={() => {}}
      onApplied={() => {}}
      onSessionLost={() => {}}
    />,
  );
}

describe("decision controls", () => {
  it("planner: approve/reject disabled with the reason; server named", async () => {
    renderProposals("planner");
    expect(
      await screen.findByRole("button", { name: "Approve & apply" }),
    ).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Reject" })).toHaveProperty("disabled", true);
    const reason = screen.getByText(/Needs the approver role/);
    expect(reason.textContent).toContain("planner");
    expect(reason.textContent).toContain("server enforces the same rule");
  });

  it("approver: decision buttons enabled, explainer names the revision check", async () => {
    renderProposals("approver");
    expect(
      await screen.findByRole("button", { name: "Approve & apply" }),
    ).toHaveProperty("disabled", false);
    expect(screen.getByRole("button", { name: "Reject" })).toHaveProperty("disabled", false);
    expect(screen.queryByText(/Needs the approver role/)).toBeNull();
    screen.getByText(/Applying checks revision 1 still holds/);
    screen.getByText(/writes 1 change/);
  });
});

describe("stale pre-flagging", () => {
  it("flags an open proposal whose base revision is behind the board", async () => {
    renderProposals("approver", 2);
    await screen.findByText("⚠ built on rev 1");
    screen.getByText(/current is rev 2/);
    screen.getByText(/Applying will be refused/);
  });

  it("a current proposal shows base rev = current", async () => {
    renderProposals("approver", 1);
    await screen.findByText(/= current ✓/);
    expect(screen.queryByText(/built on rev/)).toBeNull();
  });
});

describe("impact if approved", () => {
  it("renders the stored milestone move and critical-path change", async () => {
    renderProposals("approver");
    await screen.findAllByText("ms-1");
    expect(screen.getAllByText("2027-02-05").length).toBeGreaterThan(0);
    screen.getByText(/PC-15 enters/);
  });
});
