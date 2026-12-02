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
import {
  criticalPathMovement,
  describeChangeSet,
  isStalePending,
  minutesAsDays,
} from "./lib";
import { describeEvent } from "./boardLib";
import { changeSetKeys, soleKey } from "./copilotLib";
import { roleAllows, roleGateReason } from "./scenarioLib";
import type { TabContext } from "./Workspace";
import type {
  FieldDiff,
  HistoryEvent,
  Mutation,
  Proposal,
  User,
} from "./types";

interface ProposalsProps {
  user: User;
  active: boolean;
  currentRevision: number | null;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onApplied: () => void;
  onSessionLost: (reason: string) => void;
  /** RC1-720: report the proposal under review (and the single record it
   * changes, if any) for the Copilot's explicit page context. */
  onPageContext?: (context: TabContext | null) => void;
}

const STATUSES = ["all", "open", "applying", "applied", "rejected", "stale"];
const APPLY_POLL_MS = 700;
const APPLY_POLL_LIMIT = 20;

/** Proposal review (RC1-719): impact if approved, exact changes on apply,
 * a decision box, and the audit trail. Decision buttons are disabled with
 * the reason when the session lacks the approver role (mirrored matrix in
 * scenarioLib); the server enforces the role again on every request and
 * its refusals render verbatim. */
export default function Proposals({
  user,
  active,
  currentRevision,
  selectedId,
  onSelect,
  onApplied,
  onSessionLost,
  onPageContext,
}: ProposalsProps) {
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [filter, setFilter] = useState("all");
  const [detail, setDetail] = useState<Proposal | null>(null);
  const [events, setEvents] = useState<HistoryEvent[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [decisionNote, setDecisionNote] = useState("");
  const pollToken = useRef(0);

  const isApprover = roleAllows(user.role, "approver");

  // RC1-720: what this tab has on screen, for the Copilot's explicit page
  // context. The entity is the proposal's single changed record (never a
  // guess between several); the server revalidates it as untrusted.
  useEffect(() => {
    if (!onPageContext) return;
    if (!detail) {
      onPageContext(null);
      return;
    }
    onPageContext({
      label: `the proposal ${detail.id} (${detail.status})`,
      entity: soleKey(changeSetKeys(detail.changes)),
    });
  }, [detail, onPageContext]);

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
    setDecisionNote("");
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
    rejectProposal(proposal.id, decisionNote.trim())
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
              by {proposal.created_by}
            </span>
            {isStalePending(proposal, currentRevision) ? (
              <span className="proposal-stale-chip">
                ⚠ built on rev {proposal.base_revision}
              </span>
            ) : (
              <span className="proposal-meta">base rev {proposal.base_revision}</span>
            )}
          </button>
        ))}
      </section>

      <section className="proposal-detail" aria-label="Proposal review">
        {!selectedId && (
          <p className="diff-none">
            Select a proposal to review its impact, exact changes, and audit
            trail.
          </p>
        )}
        {selectedId && !detail && <p>Loading {selectedId}…</p>}
        {detail && (
          <>
            <p className="proposal-revline">
              {detail.id} · {detail.status} · base rev {detail.base_revision}
              {currentRevision !== null &&
                (detail.base_revision === currentRevision ? (
                  <span> = current ✓</span>
                ) : (
                  <span className="proposal-revline-moved">
                    {" "}
                    · current is rev {currentRevision}
                  </span>
                ))}
            </p>
            <header className="proposal-detail-head">
              <h3>{detail.title}</h3>
              <StatusBadge status={detail.status} />
            </header>
            <p className="proposal-meta">
              proposed by {detail.created_by} · {detail.created_at}
              {detail.scenario_id && ` · from scenario ${detail.scenario_id}`}
              {detail.decided_by &&
                ` · decided by ${detail.decided_by} at ${detail.decided_at}`}
            </p>
            {detail.decision_note && (
              <p className="pane-notice">Decision note: {detail.decision_note}</p>
            )}
            <ul className="change-lines">
              {describeChangeSet(detail.changes).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>

            {isStalePending(detail, currentRevision) && (
              <p className="warning" role="alert">
                The program has changed since this proposal was evaluated
                (revision {detail.base_revision} -&gt; {currentRevision}).
                Applying will be refused; re-evaluate the scenario and
                re-propose.
              </p>
            )}

            <h4 className="section-label">Impact if approved</h4>
            <ImpactSummary detail={detail} />

            <h4 className="section-label">
              Exact changes on apply · {detail.mutations.length}
            </h4>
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

            {(detail.status === "open" || detail.status === "applying") && (
              <div className="decision-box">
                <h4 className="section-label">Your decision</h4>
                <label className="decision-note-label">
                  Rejection note (goes into the audit trail)
                  <input
                    aria-label="Rejection note"
                    placeholder="optional"
                    value={decisionNote}
                    onChange={(event) => setDecisionNote(event.target.value)}
                  />
                </label>
                <div className="review-actions">
                  <button
                    className="btn"
                    disabled={busy || !isApprover}
                    onClick={() => handleApply(detail)}
                  >
                    {applying
                      ? "Applying…"
                      : detail.status === "applying"
                        ? "Resume apply"
                        : "Approve & apply"}
                  </button>
                  <button
                    className="btn btn-quiet"
                    disabled={busy || !isApprover}
                    onClick={() => handleReject(detail)}
                  >
                    Reject
                  </button>
                </div>
                {!isApprover && (
                  <p className="role-gate">
                    {roleGateReason("approver", user.role)}
                  </p>
                )}
                <p className="propose-note">
                  Applying checks revision {detail.base_revision} still holds,
                  snapshots state, and writes {detail.mutations.length}{" "}
                  change{detail.mutations.length === 1 ? "" : "s"} with their
                  audit events in one transaction. The server enforces the
                  approver role in the Worker and again in the Durable Object.
                </p>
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

            <h4 className="section-label">Audit trail</h4>
            {events === null && <p>Loading history…</p>}
            {events !== null && events.length === 0 && (
              <p className="diff-none">No events yet.</p>
            )}
            {events !== null && events.length > 0 && (
              <ul className="history-list">
                {events.map((event) => (
                  <li key={event.id}>
                    <span className="history-time">{event.occurred_at}</span>{" "}
                    <span className="history-sentence">
                      {describeEvent(event)}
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

/** The milestone-level impact the proposal stored, as cards, with the
 * critical-path movement sentence and the full stored diff one disclosure
 * away. Everything comes from `impact` as evaluated at the proposal's base
 * revision - nothing is recomputed here. */
function ImpactSummary({ detail }: { detail: Proposal }) {
  const milestoneIds = Object.keys(detail.impact.diff.milestones).sort();
  const movement = detail.impact.critical_path
    ? criticalPathMovement(
        detail.impact.critical_path.baseline,
        detail.impact.critical_path.scenario,
      )
    : null;
  return (
    <div className="impact-summary">
      {milestoneIds.length === 0 ? (
        <p className="diff-none">No milestone moves.</p>
      ) : (
        <div className="impact-cards">
          {milestoneIds.map((mid) => (
            <MilestoneImpactCard
              key={mid}
              id={mid}
              fields={detail.impact.diff.milestones[mid]}
            />
          ))}
        </div>
      )}
      {movement &&
        (movement.entered.length > 0 || movement.left.length > 0 ? (
          <p className="board-note">
            The dependency-only critical path changes:{" "}
            {movement.entered.length > 0 &&
              `${movement.entered.join(", ")} enter${movement.entered.length === 1 ? "s" : ""}`}
            {movement.entered.length > 0 && movement.left.length > 0 && "; "}
            {movement.left.length > 0 &&
              `${movement.left.join(", ")} leave${movement.left.length === 1 ? "s" : ""}`}
            .
          </p>
        ) : (
          <p className="board-note">
            The dependency-only critical path keeps the same stories.
          </p>
        ))}
      <details className="exact-changes">
        <summary>Full impact (stories, fields, engine notes)</summary>
        <DiffImpact
          diff={detail.impact.diff}
          criticalPath={detail.impact.critical_path}
        />
      </details>
    </div>
  );
}

/** One milestone's stored field diffs as a before → after card. A
 * known-work change renders with "≥" and the lower-bound caveat; a slip
 * past target is the risk color. */
function MilestoneImpactCard({
  id,
  fields,
}: {
  id: string;
  fields: Record<string, FieldDiff>;
}) {
  const asText = (value: unknown): string =>
    value === null || value === undefined ? "-" : String(value);
  const projected = fields.projected_finish;
  const knownWork = fields.known_work_finish;
  const slip = fields.slip_days;
  const slipAfter = typeof slip?.scenario === "number" ? slip.scenario : null;
  const rest = Object.entries(fields).filter(
    ([field]) =>
      !["projected_finish", "known_work_finish", "slip_days"].includes(field),
  );
  return (
    <div className="impact-card">
      <span className="impact-card-id">{id}</span>
      {projected && (
        <span className="impact-card-move">
          {asText(projected.baseline)} →{" "}
          <strong>{asText(projected.scenario)}</strong>
        </span>
      )}
      {knownWork && (
        <span className="impact-card-move">
          ≥ {asText(knownWork.baseline)} →{" "}
          <strong>≥ {asText(knownWork.scenario)}</strong>
          <span className="lower-bound"> lower bound only</span>
        </span>
      )}
      {slip && (
        <span
          className={`impact-card-slip${slipAfter !== null && slipAfter > 0 ? " cell-bad" : ""}`}
        >
          slip vs target: {asText(slip.baseline)} →{" "}
          <strong>{asText(slip.scenario)}</strong> days
        </span>
      )}
      {rest.map(([field, change]) => (
        <span className="impact-card-field" key={field}>
          {field.replace(/_/g, " ")}: {asText(change.baseline)} →{" "}
          {asText(change.scenario)}
        </span>
      ))}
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
