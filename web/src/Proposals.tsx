import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  applyProposal,
  fetchHistory,
  fetchProposal,
  listProposals,
  rejectProposal,
} from "./api";
import DiffImpact from "./DiffImpact";
import { describeChangeSet, isStalePending, minutesAsDays } from "./lib";
import type { HistoryEvent, Mutation, Proposal } from "./types";

interface ProposalsProps {
  active: boolean;
  currentRevision: number | null;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onApplied: () => void;
  onSessionLost: (reason: string) => void;
}

const STATUSES = ["all", "open", "applying", "applied", "rejected", "stale"];
const APPLY_POLL_MS = 700;
const APPLY_POLL_LIMIT = 20;

/** Proposal review (RC1-710): computed impact, resolved mutations, audit
 * history, approve/reject. Buttons are never gated client-side - the server
 * enforces the approver role and its refusals are rendered verbatim. */
export default function Proposals({
  active,
  currentRevision,
  selectedId,
  onSelect,
  onApplied,
  onSessionLost,
}: ProposalsProps) {
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [filter, setFilter] = useState("all");
  const [detail, setDetail] = useState<Proposal | null>(null);
  const [events, setEvents] = useState<HistoryEvent[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [rejectNote, setRejectNote] = useState("");
  const pollToken = useRef(0);

  const fail = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        onSessionLost("Your session expired - log in again.");
        return;
      }
      setError(err instanceof ApiError ? err.message : String(err));
    },
    [onSessionLost],
  );

  const refreshList = useCallback(() => {
    listProposals().then(setProposals).catch(fail);
  }, [fail]);

  const refreshDetail = useCallback(
    (id: string) => {
      fetchProposal(id).then(setDetail).catch(fail);
      fetchHistory({ entity_key: id })
        .then((payload) => setEvents(payload.events))
        .catch(fail);
    },
    [fail],
  );

  useEffect(() => {
    if (active) refreshList();
  }, [active, refreshList]);

  useEffect(() => {
    setDetail(null);
    setEvents(null);
    setError(null);
    setNotice(null);
    setRejectNote("");
    if (selectedId) refreshDetail(selectedId);
  }, [selectedId, refreshDetail]);

  const handleApply = (proposal: Proposal) => {
    setBusy(true);
    setApplying(true);
    setError(null);
    setNotice("Apply requested; the workflow validates, snapshots, then applies…");
    const token = ++pollToken.current;
    applyProposal(proposal.id)
      .then(async () => {
        // Poll until the Workflow lands the proposal in a terminal state.
        for (let i = 0; i < APPLY_POLL_LIMIT; i += 1) {
          await new Promise((resolve) => setTimeout(resolve, APPLY_POLL_MS));
          if (pollToken.current !== token) return;
          const fresh = await fetchProposal(proposal.id);
          if (fresh.status !== "applying") {
            setDetail(fresh);
            setNotice(
              fresh.status === "applied"
                ? `Applied: revision ${fresh.apply_result?.base_revision} -> ${fresh.apply_result?.new_revision}, ${fresh.apply_result?.mutations_applied} mutation(s). The board and history now reflect it.`
                : `The apply ended with status "${fresh.status}"${fresh.decision_note ? `: ${fresh.decision_note}` : "."}`,
            );
            refreshList();
            refreshDetail(proposal.id);
            onApplied();
            return;
          }
        }
        setNotice(
          "Still applying - the workflow has not finished yet. Refresh to check again.",
        );
      })
      .catch((err: unknown) => {
        setNotice(null);
        fail(err);
        // A 409 marked the proposal stale server-side; show that state.
        refreshList();
        refreshDetail(proposal.id);
      })
      .finally(() => {
        setBusy(false);
        setApplying(false);
      });
  };

  const handleReject = (proposal: Proposal) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    rejectProposal(proposal.id, rejectNote.trim())
      .then((fresh) => {
        setDetail(fresh);
        setNotice("Proposal rejected.");
        refreshList();
        refreshDetail(proposal.id);
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const visible =
    proposals?.filter((p) => filter === "all" || p.status === filter) ?? null;

  return (
    <div className="proposals">
      <section className="proposal-list" aria-label="Proposals">
        <div className="proposal-filters">
          {STATUSES.map((status) => (
            <button
              key={status}
              className={`chip chip-filter${filter === status ? " chip-filter-active" : ""}`}
              onClick={() => setFilter(status)}
            >
              {status}
            </button>
          ))}
          <button className="btn btn-quiet" onClick={refreshList}>
            Refresh
          </button>
        </div>
        {visible === null && <p>Loading…</p>}
        {visible !== null && visible.length === 0 && (
          <p className="diff-none">No proposals{filter !== "all" && ` with status ${filter}`}.</p>
        )}
        {visible?.map((proposal) => (
          <button
            key={proposal.id}
            className={`proposal-card${proposal.id === selectedId ? " proposal-card-selected" : ""}`}
            onClick={() => onSelect(proposal.id)}
          >
            <span className="proposal-head">
              <strong>{proposal.id}</strong> {proposal.title}
            </span>
            <span className="proposal-meta">
              <StatusBadge status={proposal.status} />
              {isStalePending(proposal, currentRevision) && (
                <span className="chip chip-overdue">base revision outdated</span>
              )}
              by {proposal.created_by} · base rev {proposal.base_revision}
            </span>
          </button>
        ))}
      </section>

      <section className="proposal-detail" aria-label="Proposal review">
        {!selectedId && (
          <p className="diff-none">
            Select a proposal to review its computed impact, approve it, or
            reject it.
          </p>
        )}
        {selectedId && !detail && <p>Loading {selectedId}…</p>}
        {detail && (
          <>
            <header className="proposal-detail-head">
              <h3>
                {detail.id} · {detail.title}
              </h3>
              <StatusBadge status={detail.status} />
            </header>
            <p className="proposal-meta">
              created by {detail.created_by} at {detail.created_at}
              {detail.scenario_id && ` · from scenario ${detail.scenario_id}`}
              {detail.decided_by &&
                ` · decided by ${detail.decided_by} at ${detail.decided_at}`}
            </p>
            {detail.decision_note && (
              <p className="pane-notice">Decision note: {detail.decision_note}</p>
            )}

            {isStalePending(detail, currentRevision) && (
              <p className="warning" role="alert">
                The program has changed since this proposal was evaluated
                (revision {detail.base_revision} -&gt; {currentRevision}).
                Applying will be refused; re-evaluate the scenario and
                re-propose.
              </p>
            )}

            <h4>Requested changes</h4>
            <ul className="change-lines">
              {describeChangeSet(detail.changes).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>

            <h4>Exact mutations on apply</h4>
            <table className="diff-table">
              <thead>
                <tr>
                  <th scope="col">operation</th>
                  <th scope="col">target</th>
                  <th scope="col">from</th>
                  <th scope="col">to</th>
                </tr>
              </thead>
              <tbody>
                {detail.mutations.map((mutation, index) => (
                  <MutationRow key={index} mutation={mutation} />
                ))}
              </tbody>
            </table>

            <h4>
              Computed impact{" "}
              <span className="chip chip-quiet">
                evaluated as of {detail.impact.as_of_date} at revision{" "}
                {detail.impact.state_revision}
              </span>
            </h4>
            <DiffImpact
              diff={detail.impact.diff}
              criticalPath={detail.impact.critical_path}
            />

            {(detail.status === "open" || detail.status === "applying") && (
              <div className="review-actions">
                <button
                  className="btn"
                  disabled={busy}
                  onClick={() => handleApply(detail)}
                >
                  {applying
                    ? "Applying…"
                    : detail.status === "applying"
                      ? "Resume apply"
                      : "Approve & apply"}
                </button>
                <input
                  aria-label="Rejection note"
                  placeholder="rejection note (optional)"
                  value={rejectNote}
                  onChange={(event) => setRejectNote(event.target.value)}
                />
                <button
                  className="btn btn-quiet"
                  disabled={busy}
                  onClick={() => handleReject(detail)}
                >
                  Reject
                </button>
                <span className="propose-note">
                  Requires the approver role - enforced by the server in the
                  Worker and again in the Durable Object.
                </span>
              </div>
            )}
            {detail.status === "applied" && detail.apply_result && (
              <p className="pane-notice">
                Applied at {detail.apply_result.applied_at}: revision{" "}
                {detail.apply_result.base_revision} -&gt;{" "}
                {detail.apply_result.new_revision},{" "}
                {detail.apply_result.mutations_applied} mutation(s).
              </p>
            )}

            {error && (
              <p className="pane-error" role="alert">
                {error}
              </p>
            )}
            {notice && <p className="pane-notice">{notice}</p>}

            <h4>Audit history</h4>
            {events === null && <p>Loading history…</p>}
            {events !== null && events.length === 0 && (
              <p className="diff-none">No events yet.</p>
            )}
            {events !== null && events.length > 0 && (
              <ul className="history-list">
                {events.map((event) => (
                  <li key={event.id}>
                    <span className="history-time">{event.occurred_at}</span>{" "}
                    {event.event_type.replace(/_/g, " ")}
                    {event.new_value && (
                      <span className="history-detail"> · {event.new_value}</span>
                    )}
                    <span className="history-actor">
                      {" "}
                      by {event.actor_name ?? event.actor_id}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </section>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  return <span className={`badge status proposal-status-${status}`}>{status}</span>;
}

function MutationRow({ mutation }: { mutation: Mutation }) {
  const target = mutation.story_key ?? mutation.milestone_id ?? "-";
  let from: string;
  let to: string;
  switch (mutation.op) {
    case "set_remaining":
      from = minutesAsDays(mutation.from_minutes ?? null);
      to = minutesAsDays(mutation.to_minutes ?? null);
      break;
    case "add_effort":
      from = `${mutation.estimate_days_from}d estimate`;
      to = `${mutation.estimate_days_to}d estimate (+${minutesAsDays(mutation.minutes ?? null)})`;
      break;
    default:
      from = mutation.from ?? "-";
      to = mutation.to ?? "-";
  }
  return (
    <tr>
      <th scope="row">{mutation.op.replace(/_/g, " ")}</th>
      <td>{target}</td>
      <td>{from}</td>
      <td className="diff-after">{to}</td>
    </tr>
  );
}
