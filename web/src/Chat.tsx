import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { ApiError, fetchEntity, sendChat } from "./api";
import { describePageContext, wirePageContext } from "./copilotLib";
import EvidencePanel, { type InspectorState } from "./EvidencePanel";
import { formatLongDate, provenanceTag } from "./evidenceLib";
import { lastUserMessage, optionMessage, segmentAnswer, usageEntries, wireConversation } from "./lib";
import type {
  AssistantTurn,
  ClarificationOption,
  PageContext,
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

const CONTEXT_TITLE =
  "What's on screen rides along with your next question. The server" +
  " revalidates it as untrusted, and it never overrides what the" +
  " conversation is already about - an ambiguous question is clarified," +
  " not guessed.";

// What counts as keyboard-reachable inside the panel, for the overlay's
// focus trap. Disabled controls are skipped, as the browser would.
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]),' +
  ' select:not([disabled]), textarea:not([disabled]), summary,' +
  ' [tabindex]:not([tabindex="-1"])';

/** Whether the panel is currently the narrow-screen overlay (the CSS
 * breakpoint in app.css). On desktop the rail sits in the page's normal
 * tab order and must not trap focus. */
function isOverlay(): boolean {
  return window.matchMedia?.("(max-width: 900px)").matches ?? false;
}

interface ChatProps {
  user: User;
  onSessionLost: (reason: string) => void;
  /** What the workspace has on screen; sent (view + entity only) with each
   * message and shown explicitly in the panel header. */
  pageContext: PageContext;
  minimized: boolean;
  onToggleMinimized: () => void;
  /** Record keys cited by the currently selected answer, for highlighting
   * on the board. Reported whenever the selection changes. */
  onCitedChange: (ids: string[]) => void;
}

/** The persistent Copilot panel (RC1-720). Mounted once in Workspace -
 * never per tab - so one conversation, its in-flight answers, and the
 * evidence inspector survive navigation between Board, Scenarios, and
 * Proposals. Minimizing hides the panel but keeps it mounted; an answer
 * that lands while minimized lights the pill's new-answer dot. */
export default function Chat({
  user,
  onSessionLost,
  pageContext,
  minimized,
  onToggleMinimized,
  onCitedChange,
}: ChatProps) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [inspector, setInspector] = useState<InspectorState | null>(null);
  const [unseen, setUnseen] = useState(false);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const composerRef = useRef<HTMLInputElement>(null);
  const pillRef = useRef<HTMLButtonElement>(null);
  // The send callback resolves after minimize/restore clicks; a ref keeps
  // the indicator decision on the panel's state at answer time.
  const minimizedRef = useRef(minimized);
  minimizedRef.current = minimized;

  // Keyboard focus follows the toggle: restoring moves it into the panel
  // (the composer), minimizing returns it to the launcher pill. Skipped on
  // mount so the panel never steals focus from the page it loads into.
  const prevMinimizedRef = useRef<boolean | null>(null);
  useEffect(() => {
    const prev = prevMinimizedRef.current;
    prevMinimizedRef.current = minimized;
    if (prev === null || prev === minimized) return;
    if (minimized) pillRef.current?.focus();
    else composerRef.current?.focus();
  }, [minimized]);

  // In the narrow-screen overlay, Tab wraps at the panel's edges so focus
  // never escapes into the page behind it. The desktop rail is part of the
  // page's normal tab order, so the trap stays off there.
  const trapFocus = useCallback((event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== "Tab" || !isOverlay()) return;
    const panel = panelRef.current;
    if (!panel) return;
    const focusables = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    } else if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    }
  }, []);

  useEffect(() => {
    const el = transcriptRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    // `minimized` is a dependency so restoring re-engages auto-scroll:
    // while the panel is hidden the transcript has no scroll height.
  }, [turns, pending, sendError, minimized]);

  // Restoring the panel is "seeing" the answers that arrived while it was
  // minimized.
  useEffect(() => {
    if (!minimized) setUnseen(false);
  }, [minimized]);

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
      // `page_context` names what is on screen right now; the server
      // revalidates it and conversational references take precedence.
      const conversation = wireConversation(turns);
      setTurns((prev) => [...prev, { role: "user", content: text }]);
      sendChat(text, conversation, wirePageContext(pageContext))
        .then((response) => {
          setTurns((prev) => {
            const next: Turn[] = [
              ...prev,
              { role: "assistant", content: response.answer, response },
            ];
            setSelected(next.length - 1);
            return next;
          });
          if (minimizedRef.current) setUnseen(true);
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
    [pending, turns, onSessionLost, pageContext],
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

  // Board rows highlight the records the selected answer cites.
  useEffect(() => {
    onCitedChange(selectedTurn ? selectedTurn.response.citations : []);
  }, [selectedTurn, onCitedChange]);

  return (
    <>
      <section
        className="copilot"
        aria-label="Copilot"
        hidden={minimized}
        ref={panelRef}
        onKeyDown={trapFocus}
      >
        <header className="copilot-head">
          <h2 className="section-label">Ask Copilot</h2>
          <button
            className="btn btn-quiet"
            onClick={onToggleMinimized}
            aria-label="Minimize Copilot"
          >
            Minimize
          </button>
        </header>
        <p className="copilot-context" title={CONTEXT_TITLE}>
          On {describePageContext(pageContext)}
        </p>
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
            ref={composerRef}
            value={draft}
            placeholder={`Ask as ${user.name}…`}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="Chat message"
          />
          <button className="btn" type="submit" disabled={pending || !draft.trim()}>
            Send
          </button>
        </form>
        {(selectedTurn !== null || inspector !== null) && (
          <div className="copilot-evidence">
            <EvidencePanel
              turn={selectedTurn}
              inspector={inspector}
              onCite={openRecord}
              onCloseInspector={() => setInspector(null)}
            />
          </div>
        )}
      </section>
      {minimized && (
        <button
          className="copilot-pill"
          ref={pillRef}
          onClick={onToggleMinimized}
          aria-label={
            unseen ? "Restore Copilot - new answer" : "Restore Copilot"
          }
        >
          Ask Copilot
          {unseen && (
            <span className="copilot-dot" title="New answer" aria-hidden="true" />
          )}
        </button>
      )}
    </>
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
  const tag = provenanceTag(response);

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
      {/* One provenance/narrator tag per answer (RC1-721); the as-of line
          stays visible so every answer reads as grounded and reproducible,
          and everything else sits under the Details disclosure. */}
      <div className="turn-meta">
        <span className={`chip chip-provenance chip-${tag.kind}`}>
          {tag.label}
        </span>
        <span className="meta-quiet" title={response.as_of_date}>
          as of {formatLongDate(response.as_of_date)} · revision{" "}
          {response.state_revision}
          {response.citations.length > 0 && (
            <>
              {" "}
              · {response.citations.length} source
              {response.citations.length === 1 ? "" : "s"}
            </>
          )}
        </span>
        <details
          className="turn-details"
          onClick={(event) => event.stopPropagation()}
        >
          <summary>Details</summary>
          <dl className="fact-object">
            <div className="fact-row">
              <dt>intent</dt>
              <dd>{response.intent}</dd>
            </div>
            <div className="fact-row">
              <dt>narrator</dt>
              <dd>
                {model.narrator === "deterministic"
                  ? "deterministic - rendered from the evidence without a model"
                  : "facts rendered deterministically; Workers AI adds the" +
                    " explanation below them, checked against the evidence" +
                    " (consistency filter; model text may carry no dates or" +
                    " numbers)"}
              </dd>
            </div>
            {narratorNote && (
              <div className="fact-row">
                <dt>why no model</dt>
                <dd>{narratorNote}</dd>
              </div>
            )}
            <div className="fact-row">
              <dt>model / gateway</dt>
              <dd>
                {model.model ?? "none"} · {model.gateway ?? "none"}
              </dd>
            </div>
            {model.usage && (
              <div className="fact-row">
                <dt>tokens</dt>
                <dd>
                  {usageEntries(model.usage).join(" · ")}
                </dd>
              </div>
            )}
            <div className="fact-row">
              <dt>grounded</dt>
              <dd>{response.grounded ? "yes" : "no"}</dd>
            </div>
            <div className="fact-row">
              <dt>fixture / schema</dt>
              <dd>
                fixture seed, data digest, and schema version are not in the
                chat payload (named as a payload gap, not computed here)
              </dd>
            </div>
          </dl>
        </details>
      </div>
    </div>
  );
}
