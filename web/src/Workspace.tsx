import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchBoard } from "./api";
import Board from "./Board";
import Chat from "./Chat";
import Proposals from "./Proposals";
import Scenarios from "./Scenarios";
import type { BoardData, User } from "./types";

type Tab = "chat" | "board" | "scenarios" | "proposals";

const TABS: { id: Tab; label: string }[] = [
  { id: "chat", label: "Chat" },
  { id: "board", label: "Board" },
  { id: "scenarios", label: "Scenarios" },
  { id: "proposals", label: "Proposals" },
];

interface WorkspaceProps {
  user: User;
  onSessionLost: (reason: string) => void;
}

/** The signed-in workspace. App mounts it keyed by the user's id, so every
 * piece of state below - chat transcript, board cache, scenario builder,
 * proposal selection - dies at an identity boundary (logout or expiry) and
 * can never leak into another user's session (pinned by App.test.tsx). All
 * tabs stay mounted so in-session work survives tab switches. */
export default function Workspace({ user, onSessionLost }: WorkspaceProps) {
  const [tab, setTab] = useState<Tab>("chat");
  const [board, setBoard] = useState<BoardData | null>(null);
  const [boardError, setBoardError] = useState<string | null>(null);
  const [selectedProposal, setSelectedProposal] = useState<string | null>(null);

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
      <div className="tab-pane" hidden={tab !== "chat"}>
        <Chat user={user} onSessionLost={onSessionLost} />
      </div>
      <div className="tab-pane" hidden={tab !== "board"}>
        <Board
          board={board}
          boardError={boardError}
          onRefresh={refreshBoard}
          onSessionLost={onSessionLost}
          active={tab === "board"}
        />
      </div>
      <div className="tab-pane" hidden={tab !== "scenarios"}>
        <Scenarios
          board={board}
          user={user}
          active={tab === "scenarios"}
          onSessionLost={onSessionLost}
          onProposalCreated={handleProposalCreated}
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
        />
      </div>
    </div>
  );
}
