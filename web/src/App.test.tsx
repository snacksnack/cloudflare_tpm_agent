// @vitest-environment jsdom
//
// Identity-boundary regression tests: a session ending (logout or expiry)
// must clear the previous user's transcript, evidence inspector, and echoed
// follow-up context before another user signs in. A transcript surviving a
// *network error* is correct behavior; surviving an *identity change* is not.

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import type { ChatResponse, Role } from "./types";

const api = vi.hoisted(() => ({
  fetchSession: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  sendChat: vi.fn(),
  fetchEntity: vi.fn(),
  // RC1-710 workspace surface.
  fetchBoard: vi.fn(),
  fetchHistory: vi.fn(),
  listScenarios: vi.fn(),
  createScenario: vi.fn(),
  deleteScenario: vi.fn(),
  evaluateWhatIf: vi.fn(),
  evaluateScenario: vi.fn(),
  listProposals: vi.fn(),
  fetchProposal: vi.fn(),
  createProposal: vi.fn(),
  rejectProposal: vi.fn(),
  applyProposal: vi.fn(),
}));

vi.mock("./api", () => {
  class ApiError extends Error {
    status: number;
    code: string | undefined;
    constructor(status: number, message: string, code?: string) {
      super(message);
      this.status = status;
      this.code = code;
    }
  }
  return { ApiError, ...api };
});

import { ApiError } from "./api";

const USERS: Record<string, { id: string; name: string; role: Role }> = {
  "demo-viewer": { id: "demo-viewer", name: "Demo Viewer", role: "viewer" },
  "demo-planner": { id: "demo-planner", name: "Demo Planner", role: "planner" },
};

function chatResponse(answer: string, citations: string[]): ChatResponse {
  return {
    answer,
    intent: "entity_status",
    grounded: citations.length > 0,
    citations,
    evidence: {},
    clarification: null,
    refusal: null,
    context: { intent: "entity_status", entities: citations, state_revision: 1 },
    as_of_date: "2026-12-01",
    state_revision: 1,
    model: { narrator: "deterministic", model: null, gateway: null },
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  // No existing session at boot; demo login resolves by user id.
  api.fetchSession.mockRejectedValue(new ApiError(401, "unauthorized"));
  api.login.mockImplementation((id: string) =>
    Promise.resolve({ user: USERS[id], demo_mode: true }),
  );
  api.logout.mockResolvedValue({ ok: true });
  api.fetchEntity.mockResolvedValue({ kind: "story", key: "PC-1" });
  api.fetchBoard.mockResolvedValue({
    as_of_date: "2026-12-01",
    state_revision: 1,
    epics: [],
    milestones: [],
    critical_path: { critical_keys: [], assumptions: [], note: "" },
    overcommitment: [],
    unknown_work_by_assignee: {},
    cycles: [],
  });
  api.fetchHistory.mockResolvedValue({ events: [] });
  api.listScenarios.mockResolvedValue([]);
  api.listProposals.mockResolvedValue([]);
});

afterEach(cleanup);

async function loginAs(name: string) {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(name) }));
  await screen.findByPlaceholderText(`Ask as ${name}…`);
}

async function sendMessage(text: string, answerMarker: string) {
  const input = screen.getByLabelText("Chat message");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(new RegExp(answerMarker));
}

/** Build viewer state worth leaking: a transcript turn with follow-up
 * context, and an open evidence inspector. */
async function buildViewerState() {
  render(<App />);
  api.sendChat.mockResolvedValue(chatResponse("[PC-1] is in progress.", ["PC-1"]));
  await loginAs("Demo Viewer");
  await sendMessage("status of PC-1", "is in progress");
  expect(api.sendChat).toHaveBeenLastCalledWith("status of PC-1", []);
  fireEvent.click(screen.getByRole("button", { name: "PC-1" }));
  await screen.findByText("Record");
}

async function expectFreshPlannerSession() {
  await loginAs("Demo Planner");
  // Transcript and inspector from the viewer session are gone.
  expect(screen.queryByText(/is in progress/)).toBeNull();
  expect(screen.queryByText("Record")).toBeNull();
  // The empty-transcript starters are back.
  screen.getByText(/start with one of these/);
  // And the next turn carries no echoed conversation: the viewer's
  // follow-up context (entities, state revision) does not leak.
  api.sendChat.mockResolvedValue(chatResponse("Fresh answer.", []));
  await sendMessage("how's the program?", "Fresh answer");
  expect(api.sendChat).toHaveBeenLastCalledWith("how's the program?", []);
}

describe("identity boundary", () => {
  it("logout clears transcript, inspector, and follow-up context", async () => {
    await buildViewerState();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByText("Logged out.");
    await expectFreshPlannerSession();
  });

  it("session expiry clears transcript, inspector, and follow-up context", async () => {
    await buildViewerState();
    api.sendChat.mockRejectedValue(new ApiError(401, "session expired"));
    const input = screen.getByLabelText("Chat message");
    fireEvent.change(input, { target: { value: "one more" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Your session expired - log in again.");
    await expectFreshPlannerSession();
  });

  it("logout clears workspace state beyond chat (scenario builder, tab)", async () => {
    render(<App />);
    await loginAs("Demo Viewer");
    // Build workspace state worth leaking: a scenario-builder row with a
    // typed story key.
    fireEvent.click(screen.getByRole("button", { name: "Scenarios" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "+ Report a finish delay" }),
    );
    fireEvent.change(screen.getByLabelText("Target for row 1"), {
      target: { value: "PC-99" },
    });
    expect(api.listScenarios).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByText("Logged out.");
    await loginAs("Demo Planner");

    // The workspace returns on the chat tab with no leaked builder state.
    fireEvent.click(screen.getByRole("button", { name: "Scenarios" }));
    await screen.findByText(/Build a change set/);
    expect(screen.queryByLabelText("Target for row 1")).toBeNull();
    expect(screen.queryByDisplayValue("PC-99")).toBeNull();
    // The new session fetched its own data rather than reusing the cache.
    expect(api.listScenarios).toHaveBeenCalledTimes(2);
    expect(api.fetchBoard.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("a network error keeps the transcript (not an identity boundary)", async () => {
    await buildViewerState();
    api.sendChat.mockRejectedValue(new ApiError(0, "The API is unreachable."));
    const input = screen.getByLabelText("Chat message");
    fireEvent.change(input, { target: { value: "one more" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText(/didn't go through/);
    // Same user, same session: the transcript stays.
    screen.getByText(/is in progress/);
  });
});
