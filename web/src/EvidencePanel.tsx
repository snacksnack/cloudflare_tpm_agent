import { buildEvidenceView } from "./evidenceLib";
import EvidenceView from "./EvidenceView";
import type { AssistantTurn } from "./types";

export type InspectorState =
  | { id: string; state: "loading" }
  | { id: string; state: "ready"; record: Record<string, unknown> }
  | { id: string; state: "error"; error: string };

interface EvidencePanelProps {
  turn: AssistantTurn | null;
  inspector: InspectorState | null;
  onCite: (id: string) => void;
  onCloseInspector: () => void;
}

/** The authoritative half of every answer: the records and deterministic
 * computations the backend grounded the answer in. The prose in the chat
 * column is narration over these facts (checked by a consistency filter);
 * when the two could ever disagree, this panel is the one to trust. */
export default function EvidencePanel({
  turn,
  inspector,
  onCite,
  onCloseInspector,
}: EvidencePanelProps) {
  const response = turn?.response ?? null;
  const citations = new Set(response?.citations ?? []);
  const hasEvidence =
    response !== null && Object.keys(response.evidence).length > 0;

  return (
    <aside className="evidence-panel" aria-label="Evidence">
      <header className="evidence-header">
        <h2>Evidence</h2>
        <p className="evidence-note">
          Authoritative facts, computed deterministically from program data.
          The chat answer is narration over these records and is discarded
          for a deterministic rendering when it fails validation.
        </p>
      </header>

      {inspector && (
        <section className="inspector">
          <div className="inspector-head">
            <h3>
              Record <span className="inspector-id">{inspector.id}</span>
            </h3>
            <button className="btn btn-quiet" onClick={onCloseInspector}>
              Close
            </button>
          </div>
          {inspector.state === "loading" && <p>Loading record…</p>}
          {inspector.state === "error" && (
            <p className="inspector-error">{inspector.error}</p>
          )}
          {inspector.state === "ready" && (
            <FactTree value={inspector.record} citations={citations} onCite={onCite} />
          )}
        </section>
      )}

      {!response && (
        <p className="evidence-empty">
          Ask something; each answer's evidence lands here. Click an answer to
          bring its evidence back.
        </p>
      )}
      {response && !hasEvidence && (
        <p className="evidence-empty">
          No evidence for this turn
          {response.refusal
            ? " - the question was refused rather than answered."
            : response.clarification
              ? " - the copilot asked for clarification instead."
              : "."}
        </p>
      )}
      {response && hasEvidence && (
        <EvidenceBody
          response={response}
          citations={citations}
          onCite={onCite}
        />
      )}
    </aside>
  );
}

/** RC1-721: the question-shaped evidence view, with the raw data tree one
 * disclosure away. When no view matches the evidence shape, the raw tree
 * is the rendering - a readable fallback, never a hidden one. */
function EvidenceBody({
  response,
  citations,
  onCite,
}: {
  response: AssistantTurn["response"];
  citations: Set<string>;
  onCite: (id: string) => void;
}) {
  const view = buildEvidenceView(response);
  return (
    <section className="evidence-body">
      {view !== null ? (
        <>
          <EvidenceView
            view={view}
            citations={citations}
            asOf={response.as_of_date}
            onCite={onCite}
          />
          <details className="raw-evidence">
            <summary>Raw evidence</summary>
            <FactTree
              value={response.evidence}
              citations={citations}
              onCite={onCite}
            />
          </details>
        </>
      ) : (
        <FactTree
          value={response.evidence}
          citations={citations}
          onCite={onCite}
        />
      )}
      {response.citations.length > 0 && (
        <p className="ev-sources">
          Sources · {response.citations.length}:{" "}
          {response.citations.map((id, index) => (
            <span key={id}>
              {index > 0 && " "}
              <button className="citation" onClick={() => onCite(id)}>
                {id}
              </button>
            </span>
          ))}
        </p>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Generic fact renderer
// ---------------------------------------------------------------------------

interface FactTreeProps {
  value: unknown;
  citations: Set<string>;
  onCite: (id: string) => void;
}

/** Render any evidence value. The shape varies by intent, so this walks the
 * structure generically; strings naming cited records become clickable. */
function FactTree({ value, citations, onCite }: FactTreeProps) {
  if (value === null || value === undefined) {
    return <span className="fact-null">-</span>;
  }
  if (typeof value === "string") {
    if (citations.has(value)) {
      return (
        <button className="citation" onClick={() => onCite(value)}>
          {value}
        </button>
      );
    }
    return <span className="fact-value">{value}</span>;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return <span className="fact-value fact-literal">{String(value)}</span>;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="fact-null">none</span>;
    return (
      <ul className="fact-list">
        {value.map((item, index) => (
          <li key={index}>
            <FactTree value={item} citations={citations} onCite={onCite} />
          </li>
        ))}
      </ul>
    );
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) return <span className="fact-null">empty</span>;
  return (
    <dl className="fact-object">
      {entries.map(([key, item]) => (
        <div className="fact-row" key={key}>
          <dt>
            {citations.has(key) ? (
              <button className="citation" onClick={() => onCite(key)}>
                {key}
              </button>
            ) : (
              key.replace(/_/g, " ")
            )}
          </dt>
          <dd>
            <FactTree value={item} citations={citations} onCite={onCite} />
          </dd>
        </div>
      ))}
    </dl>
  );
}
