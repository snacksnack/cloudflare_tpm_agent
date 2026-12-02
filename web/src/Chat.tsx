import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchEntity, sendChat } from "./api";
import EvidencePanel, { type InspectorState } from "./EvidencePanel";
import { lastUserMessage, optionMessage, segmentAnswer, wireConversation } from "./lib";
import type {
  AssistantTurn,
  ClarificationOption,
  Turn,
  User,
} from "./types";

// Starter questions covering C1-C4 (the story's exit criteria), askable
// against the seeded fixture program.
const STARTERS = [
  "How's the program doing overall?",
  "The story about rate limiting - who owns it?",
  "When did PC-23 start, and when will it finish?",
  "What's blocking PC-24?",
];

interface ChatProps {
  user: User;
  onSessionLost: (reason: string) => void;
}

export default function Chat({ user, onSessionLost }: ChatProps) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [inspector, setInspector] = useState<InspectorState | null>(null);
  const transcriptRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = transcriptRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns, pending, sendError]);

  const send = useCallback(
    (message: string) => {
      const text = message.trim();
      if (!text || pending) return;
      setPending(true);
      setSendError(null);
      setDraft("");
      // The new message rides in `message`; everything before it is echoed
      // as `conversation`, assistant contexts included, so follow-ups and
      // "apply that change" stay bound to the backend's state revision.
      const conversation = wireConversation(turns);
      setTurns((prev) => [...prev, { role: "user", content: text }]);
      sendChat(text, conversation)
        .then((response) => {
          setTurns((prev) => {
            const next: Turn[] = [
              ...prev,
              { role: "assistant", content: response.answer, response },
            ];
            setSelected(next.length - 1);
            return next;
          });
        })
        .catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 401) {
            onSessionLost("Your session expired - log in again.");
            return;
          }
          setSendError(
            error instanceof ApiError ? error.message : String(error),
          );
        })
        .finally(() => setPending(false));
    },
    [pending, turns, onSessionLost],
  );

  const openRecord = useCallback((id: string) => {
    setInspector({ id, state: "loading" });
    fetchEntity(id)
      .then((record) => setInspector({ id, state: "ready", record }))
      .catch((error: unknown) => {
        const message =
          error instanceof ApiError && error.status === 404
            ? "No standalone record view for this id; its facts are in the evidence below."
            : error instanceof ApiError
              ? error.message
              : String(error);
        setInspector({ id, state: "error", error: message });
      });
  }, []);

  const handleOption = useCallback(
    (option: ClarificationOption) => {
      send(optionMessage(option, lastUserMessage(turns)));
    },
    [send, turns],
  );

  const selectedTurn =
    selected !== null && turns[selected]?.role === "assistant"
      ? (turns[selected] as AssistantTurn)
      : null;

  return (
    <div className="chat-layout">
      <section className="chat" aria-label="Chat">
        <div className="transcript" ref={transcriptRef}>
          {turns.length === 0 && (
            <div className="starters">
              <p>
                Ask about the seeded program, or start with one of these:
              </p>
              {STARTERS.map((question) => (
                <button
                  key={question}
                  className="starter"
                  onClick={() => send(question)}
                  disabled={pending}
                >
                  {question}
                </button>
              ))}
            </div>
          )}
          {turns.map((turn, index) =>
            turn.role === "user" ? (
              <div key={index} className="turn turn-user">
                <div className="bubble bubble-user">{turn.content}</div>
              </div>
            ) : (
              <AssistantMessage
                key={index}
                turn={turn}
                selected={index === selected}
                pending={pending}
                onSelect={() => setSelected(index)}
                onCite={openRecord}
                onOption={handleOption}
              />
            ),
          )}
          {pending && <div className="turn-pending">Thinking…</div>}
          {sendError && (
            <div className="send-error" role="alert">
              <strong>That didn't go through:</strong> {sendError}
              <p className="send-error-hint">
                The message above was not answered - adjust it or try again.
              </p>
            </div>
          )}
        </div>
        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault();
            send(draft);
          }}
        >
          <input
            type="text"
            value={draft}
            placeholder={`Ask as ${user.name}…`}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="Chat message"
          />
          <button className="btn" type="submit" disabled={pending || !draft.trim()}>
            Send
          </button>
        </form>
      </section>
      <EvidencePanel
        turn={selectedTurn}
        inspector={inspector}
        onCite={openRecord}
        onCloseInspector={() => setInspector(null)}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// One assistant message
// ---------------------------------------------------------------------------

interface AssistantMessageProps {
  turn: AssistantTurn;
  selected: boolean;
  pending: boolean;
  onSelect: () => void;
  onCite: (id: string) => void;
  onOption: (option: ClarificationOption) => void;
}

function AssistantMessage({
  turn,
  selected,
  pending,
  onSelect,
  onCite,
  onOption,
}: AssistantMessageProps) {
  const { response } = turn;
  const { model } = response;
  const clarification = response.clarification;
  const refusal = response.refusal;
  const narratorNote = model.fallback_reason ?? model.note;

  return (
    <div
      className={`turn turn-assistant${selected ? " turn-selected" : ""}`}
      onClick={onSelect}
    >
      <div
        className={`bubble bubble-assistant${refusal ? " bubble-refusal" : ""}${clarification ? " bubble-clarification" : ""}`}
      >
        <p className="answer">
          {segmentAnswer(response.answer, response.citations).map(
            (segment, index) =>
              segment.kind === "citation" ? (
                <button
                  key={index}
                  className="citation"
                  title={`Open record ${segment.id}`}
                  onClick={(event) => {
                    event.stopPropagation();
                    onSelect();
                    onCite(segment.id);
                  }}
                >
                  {segment.id}
                </button>
              ) : (
                <span key={index}>{segment.text}</span>
              ),
          )}
        </p>
        {clarification?.options && clarification.options.length > 0 && (
          <div className="options">
            {clarification.options.map((option) => (
              <button
                key={option.label}
                className="option"
                disabled={pending}
                onClick={(event) => {
                  event.stopPropagation();
                  onOption(option);
                }}
              >
                {option.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="turn-meta">
        <span className="chip chip-intent">{response.intent}</span>
        {refusal ? (
          <span className="chip chip-refusal">refused</span>
        ) : clarification ? (
          <span className="chip chip-clarification">needs clarification</span>
        ) : response.grounded ? (
          <span className="chip chip-grounded">
            grounded · {response.citations.length} citation
            {response.citations.length === 1 ? "" : "s"}
          </span>
        ) : (
          <span className="chip chip-ungrounded">not grounded</span>
        )}
        {model.narrator === "deterministic" ? (
          <span
            className="chip chip-deterministic"
            title={narratorNote ?? "Rendered from the evidence without a model."}
          >
            deterministic rendering - no model
          </span>
        ) : (
          <span
            className="chip chip-model"
            title="Model narration is checked against the evidence (consistency filter) and replaced by the deterministic rendering when it fails."
          >
            Workers AI · {model.model}
          </span>
        )}
        <span className="chip chip-quiet">
          as of {response.as_of_date} · rev {response.state_revision}
        </span>
      </div>
      {model.narrator === "deterministic" && narratorNote && (
        <div className="narrator-note">{narratorNote}</div>
      )}
    </div>
  );
}
