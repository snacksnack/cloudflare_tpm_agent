import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, fetchBoard } from "./api";
import Board from "./Board";
import Chat from "./Chat";
import Proposals from "./Proposals";
import Scenarios from "./Scenarios";
import type { BoardData, PageContext, User } from "./types";

type Tab = "board" | "scenarios" | "proposals";

const TABS: { id: Tab; label: string }[] = [
  { id: "board", label: "Board" },
  { id: "scenarios", label: "Scenarios" },
  { id: "proposals", label: "Proposals" },
];

/** What a tab reports as its on-screen context (RC1-720): a display label
 * and the single record it points at, if any. */
export interface TabContext {
  label: string;
  entity: string | null;
}

interface WorkspaceProps {
  user: User;
  onSessionLost: (reason: string) => void;
}

/** The signed-in workspace. App mounts it keyed by the user's id, so every
 * piece of state below - chat transcript, board cache, scenario builder,
 * proposal selection - dies at an identity boundary (logout or expiry) and
 * can never leak into another user's session (pinned by App.test.tsx). All
 * tabs stay mounted so in-session work survives tab switches, and the
 * Copilot panel (RC1-720) is mounted here - once, beside the tabs, never
 * per tab - so one conversation and its in-flight answers survive
 * navigation. */
export default function Workspace({ user, onSessionLost }: WorkspaceProps) {
  const [tab, setTab] = useState<Tab>("board");
  const [board, setBoard] = useState<BoardData | null>(null);
  const [boardError, setBoardError] = useState<string | null>(null);
  const [selectedProposal, setSelectedProposal] = useState<string | null>(null);
  // Copilot panel state that must live outside the panel: minimization
  // affects the workspace layout, and the cited records highlight on the
  // board. On narrow screens the panel starts minimized (it overlays the
  // page there).
  const [copilotMin, setCopilotMin] = useState<boolean>(
    () =>
      typeof window !== "undefined" &&
      (window.matchMedia?.("(max-width: 900px)").matches ?? false),
  );
  const [cited, setCited] = useState<string[]>([]);
  const [scenarioContext, setScenarioContext] = useState<TabContext | null>(
    null,
  );
  const [proposalContext, setProposalContext] = useState<TabContext | null>(
    null,
  );

  const refreshBoard = useCallback(() => {
    fetchBoard()
      .then((data) => {
        setBoard(data);
        setBoardError(null);
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          onSessionLost("Your session expired - log in again.");
          return;
        }
        setBoardError(error instanceof ApiError ? error.message : String(error));
      });
  }, [onSessionLost]);

  useEffect(() => {
    refreshBoard();
  }, [refreshBoard]);

  const openTab = (next: Tab) => {
    setTab(next);
    // The board is the live view of program state: refetch on entry so an
    // applied proposal is visible without a manual refresh.
    if (next === "board") refreshBoard();
  };

  const handleProposalCreated = useCallback((id: string) => {
    setSelectedProposal(id);
    setTab("proposals");
  }, []);

  const toggleCopilot = useCallback(() => setCopilotMin((v) => !v), []);

  // The Copilot's explicit on-screen context: the active tab plus what that
  // tab reports as selected. Board selection does not exist, so the board
  // context is just the view.
  const pageContext: PageContext = useMemo(() => {
    if (tab === "scenarios") {
      return {
        view: "scenarios",
        label: scenarioContext?.label ?? "the Scenarios tab",
        entity: scenarioContext?.entity ?? null,
      };
    }
    if (tab === "proposals") {
      return {
        view: "proposals",
        label: proposalContext?.label ?? "the Proposals tab",
        entity: proposalContext?.entity ?? null,
      };
    }
    return { view: "board", label: "the Board", entity: null };
  }, [tab, scenarioContext, proposalContext]);

  const citedKeys = useMemo(() => new Set(cited), [cited]);

  return (
    <div className="workspace">
      <nav className="tabs" aria-label="Views">
        {TABS.map(({ id, label }) => (
          <button
            key={id}
            className={`tab${tab === id ? " tab-active" : ""}`}
            aria-current={tab === id ? "page" : undefined}
            onClick={() => openTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>
      <div
        className={`workspace-split${copilotMin ? " workspace-split-solo" : ""}`}
      >
        <div className="workspace-main">
          <div className="tab-pane" hidden={tab !== "board"}>
            <Board
              board={board}
              boardError={boardError}
              onRefresh={refreshBoard}
              onSessionLost={onSessionLost}
              active={tab === "board"}
              citedKeys={citedKeys}
            />
          </div>
          <div className="tab-pane" hidden={tab !== "scenarios"}>
            <Scenarios
              board={board}
              user={user}
              active={tab === "scenarios"}
              onSessionLost={onSessionLost}
              onProposalCreated={handleProposalCreated}
              onPageContext={setScenarioContext}
            />
          </div>
          <div className="tab-pane" hidden={tab !== "proposals"}>
            <Proposals
              user={user}
              active={tab === "proposals"}
              currentRevision={board?.state_revision ?? null}
              selectedId={selectedProposal}
              onSelect={setSelectedProposal}
              onApplied={refreshBoard}
              onSessionLost={onSessionLost}
              onPageContext={setProposalContext}
            />
          </div>
        </div>
        <Chat
          user={user}
          onSessionLost={onSessionLost}
          pageContext={pageContext}
          minimized={copilotMin}
          onToggleMinimized={toggleCopilot}
          onCitedChange={setCited}
        />
      </div>
    </div>
  );
}
