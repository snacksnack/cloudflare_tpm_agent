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
  fetchAuthMode: vi.fn(),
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
  api.fetchAuthMode.mockResolvedValue({
    mode: "demo",
    detail: "Demo mode: seeded demo users, local development only.",
  });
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
  // The default tab is the board, so the page context names it (RC1-720).
  expect(api.sendChat).toHaveBeenLastCalledWith("status of PC-1", [], {
    view: "board",
    entity: null,
  });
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
  expect(api.sendChat).toHaveBeenLastCalledWith("how's the program?", [], {
    view: "board",
    entity: null,
  });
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

    // The workspace returns on the board tab with no leaked builder state.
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

// ---------------------------------------------------------------------------
// RC1-720: the persistent Copilot panel
// ---------------------------------------------------------------------------

describe("persistent copilot panel (RC1-720)", () => {
  it("keeps the conversation and an in-flight answer across minimize and navigation", async () => {
    render(<App />);
    await loginAs("Demo Viewer");
    let resolveAnswer: (response: ChatResponse) => void = () => {};
    api.sendChat.mockImplementation(
      () => new Promise<ChatResponse>((res) => (resolveAnswer = res)),
    );
    const input = screen.getByLabelText("Chat message");
    fireEvent.change(input, { target: { value: "status of PC-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    // Minimize while the answer is still in flight, then navigate away.
    fireEvent.click(screen.getByRole("button", { name: "Minimize Copilot" }));
    fireEvent.click(screen.getByRole("button", { name: "Scenarios" }));

    // The answer lands while minimized: the pill shows the new-answer
    // indicator instead of dropping the response.
    resolveAnswer(chatResponse("[PC-1] is in progress.", ["PC-1"]));
    const pill = await screen.findByRole("button", {
      name: "Restore Copilot - new answer",
    });
    fireEvent.click(pill);

    // Restored on another tab: the whole conversation is intact and the
    // indicator is gone (the pill only exists while minimized).
    screen.getByText(/is in progress/);
    expect(screen.queryByRole("button", { name: /Restore Copilot/ })).toBeNull();

    // Further navigation never resets the transcript.
    fireEvent.click(screen.getByRole("button", { name: "Proposals" }));
    screen.getByText(/is in progress/);
    fireEvent.click(screen.getByRole("button", { name: "Board" }));
    screen.getByText(/is in progress/);
  });

  it("shows the active tab's context explicitly and sends it with the message", async () => {
    render(<App />);
    await loginAs("Demo Viewer");
    screen.getByText(/On the Board/);

    // Build a one-record scenario draft; the context line and the wire
    // context both carry it.
    fireEvent.click(screen.getByRole("button", { name: "Scenarios" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "+ Report a finish delay" }),
    );
    fireEvent.change(screen.getByLabelText("Target for row 1"), {
      target: { value: "PC-9" },
    });
    await screen.findByText(/On an unsaved Scenarios draft \(1 change\) · PC-9/);

    api.sendChat.mockResolvedValue(chatResponse("Answered.", []));
    await sendMessage("when will it finish?", "Answered");
    expect(api.sendChat).toHaveBeenLastCalledWith("when will it finish?", [], {
      view: "scenarios",
      entity: "PC-9",
    });

    // Back on the board the context returns to the view itself.
    fireEvent.click(screen.getByRole("button", { name: "Board" }));
    screen.getByText(/On the Board/);
    api.sendChat.mockResolvedValue(chatResponse("Board answer.", []));
    await sendMessage("and overall?", "Board answer");
    // The conversation echo carries the earlier turns; only the page
    // context is under test here.
    expect(api.sendChat).toHaveBeenLastCalledWith(
      "and overall?",
      expect.any(Array),
      { view: "board", entity: null },
    );
  });
});

describe("copilot review checks (RC1-720)", () => {
  it("an answer keeps the context it was asked under when navigation happens mid-flight", async () => {
    render(<App />);
    await loginAs("Demo Viewer");
    let resolveAnswer: (response: ChatResponse) => void = () => {};
    api.sendChat.mockImplementation(
      () => new Promise<ChatResponse>((res) => (resolveAnswer = res)),
    );
    fireEvent.change(screen.getByLabelText("Chat message"), {
      target: { value: "status of PC-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    // Navigate and change the on-screen context while the request is in
    // flight: open Scenarios and point a draft row at PC-9.
    fireEvent.click(screen.getByRole("button", { name: "Scenarios" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "+ Report a finish delay" }),
    );
    fireEvent.change(screen.getByLabelText("Target for row 1"), {
      target: { value: "PC-9" },
    });

    resolveAnswer(chatResponse("[PC-1] is in progress.", ["PC-1"]));
    await screen.findByText(/is in progress/);

    // The request went out exactly once, with the context it was asked
    // under (the board) - navigation did not relabel or re-send it.
    expect(api.sendChat).toHaveBeenCalledTimes(1);
    expect(api.sendChat).toHaveBeenLastCalledWith("status of PC-1", [], {
      view: "board",
      entity: null,
    });

    // Only the *next* question picks up the new page's context.
    api.sendChat.mockResolvedValue(chatResponse("Second answer.", []));
    await sendMessage("and now?", "Second answer");
    expect(api.sendChat).toHaveBeenLastCalledWith(
      "and now?",
      expect.any(Array),
      { view: "scenarios", entity: "PC-9" },
    );
  });

  it("overlay focus: enters the panel, is trapped at the edges, returns to the launcher", async () => {
    // Narrow viewport: the workspace starts minimized and the open panel
    // is the full-screen overlay, where the focus trap is active.
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = ((query: string) =>
      ({
        matches: true,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList) as typeof window.matchMedia;
    try {
      render(<App />);
      await loginAs("Demo Viewer");
      const pill = screen.getByRole("button", { name: "Restore Copilot" });
      fireEvent.click(pill);

      // Focus enters the overlay (the composer).
      const input = screen.getByLabelText("Chat message");
      expect(document.activeElement).toBe(input);

      // Tab from the last focusable wraps to the first; Shift+Tab from the
      // first wraps back - focus never escapes into the page behind.
      const minimize = screen.getByRole("button", { name: "Minimize Copilot" });
      fireEvent.keyDown(input, { key: "Tab" });
      expect(document.activeElement).toBe(minimize);
      fireEvent.keyDown(minimize, { key: "Tab", shiftKey: true });
      expect(document.activeElement).toBe(input);

      // Closing the overlay returns focus to the launcher pill.
      fireEvent.click(minimize);
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Restore Copilot" }),
      );
    } finally {
      window.matchMedia = originalMatchMedia;
    }
  });
});

describe("login modes (RC1-716)", () => {
  it("okta mode offers Okta sign-in and hides the demo roster", async () => {
    api.fetchAuthMode.mockResolvedValue({
      mode: "okta",
      detail: "Okta OIDC is configured; demo login is disabled.",
    });
    render(<App />);
    await screen.findByRole("button", { name: /Sign in with Okta/ });
    expect(screen.queryByRole("button", { name: /Demo Viewer/ })).toBeNull();
    expect(screen.queryByText(/Demo mode\./)).toBeNull();
  });

  it("demo mode shows the roster with the local-only flag", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Demo Viewer/ });
    screen.getByText(/local development/);
    expect(
      screen.queryByRole("button", { name: /Sign in with Okta/ }),
    ).toBeNull();
  });

  it("disabled mode shows the fail-closed reason and no login path", async () => {
    api.fetchAuthMode.mockResolvedValue({
      mode: "disabled",
      detail: "No identity provider is configured; login is disabled.",
    });
    render(<App />);
    await screen.findByText(/login is disabled/);
    expect(screen.queryByRole("button", { name: /Demo Viewer/ })).toBeNull();
    expect(
      screen.queryByRole("button", { name: /Sign in with Okta/ }),
    ).toBeNull();
  });

  it("surfaces and consumes the callback's auth_error code", async () => {
    api.fetchAuthMode.mockResolvedValue({
      mode: "okta",
      detail: "Okta OIDC is configured; demo login is disabled.",
    });
    window.history.replaceState(null, "", "/?auth_error=no_role_assigned");
    render(<App />);
    await screen.findByText(/no Program Copilot role/);
    // The code is consumed: the URL is clean, so a reload won't re-show it.
    expect(window.location.search).toBe("");
  });
});
