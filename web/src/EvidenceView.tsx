// RC1-721: question-shaped evidence views. Each view renders the
// authoritative structured facts for one kind of question; prose stays in
// the chat column. Dates here come from structured evidence fields and are
// formatted for display (UI-only; the ISO value rides in the title
// attribute). Record keys become clickable citations only when the backend
// listed them in the response's `citations`.

import type { ReactNode } from "react";
import { calendarDaysBetween } from "./boardLib";
import {
  formatShortDate,
  type BeforeAfterRow,
  type BeforeAfterView,
  type CriticalPathView,
  type DependenciesView,
  type DepNode,
  type EpicComparisonView,
  type EvidenceView as EvidenceViewModel,
  type MilestoneForecastsView,
  type StoryFactsView,
} from "./evidenceLib";
import { labelForCode } from "./lib";
import type { Completeness } from "./types";

interface ViewProps {
  view: EvidenceViewModel;
  citations: Set<string>;
  asOf: string;
  onCite: (id: string) => void;
}

export default function EvidenceView({ view, citations, asOf, onCite }: ViewProps) {
  const cite = (id: string) =>
    citations.has(id) ? (
      <button className="citation" onClick={() => onCite(id)}>
        {id}
      </button>
    ) : (
      <span className="ev-key">{id}</span>
    );
  const date = (iso: string | null, fallback = "-") =>
    iso === null ? (
      <span className="fact-null">{fallback}</span>
    ) : (
      <span title={iso}>{formatShortDate(iso, asOf)}</span>
    );

  switch (view.kind) {
    case "story_facts":
      return <StoryFacts view={view} cite={cite} date={date} asOf={asOf} />;
    case "epic_comparison":
      return <EpicComparison view={view} cite={cite} date={date} />;
    case "dependencies":
      return <Dependencies view={view} cite={cite} date={date} asOf={asOf} />;
    case "before_after":
      return <BeforeAfter view={view} cite={cite} date={date} />;
    case "milestone_forecasts":
      return <MilestoneForecasts view={view} cite={cite} date={date} />;
    case "critical_path":
      return <CriticalPath view={view} cite={cite} />;
  }
}

type CiteFn = (id: string) => ReactNode;
type DateFn = (iso: string | null, fallback?: string) => ReactNode;

/** Evidence completeness as a shape plus words (docs/ui-decisions.md): one
 * meaning per glyph, reasons and assumptions spelled out verbatim via
 * labelForCode, never color alone. */
function CaveatLines({
  completeness,
  assumptions,
  reasons,
}: {
  completeness: Completeness | null;
  assumptions: string[];
  reasons: { code: string; storyKeys?: string[] }[];
}) {
  if (completeness === null) return null;
  if (completeness === "complete") {
    return (
      <p className="ev-caveat">
        <span aria-hidden="true">●</span> evidence complete
      </p>
    );
  }
  if (completeness === "assumption_dependent") {
    return (
      <div className="ev-caveat">
        <p>
          <span aria-hidden="true">◐</span> relies on {assumptions.length}{" "}
          assumption{assumptions.length === 1 ? "" : "s"}
        </p>
        <ul>
          {assumptions.map((code) => (
            <li key={code}>{labelForCode(code)}</li>
          ))}
        </ul>
      </div>
    );
  }
  return (
    <div className="ev-caveat">
      <p>
        <span aria-hidden="true">○</span> incomplete forecast
      </p>
      <ul>
        {reasons.map((reason, index) => (
          <li key={index}>
            {labelForCode(reason.code)}
            {reason.storyKeys && reason.storyKeys.length > 0 && (
              <> ({reason.storyKeys.join(", ")})</>
            )}
          </li>
        ))}
        {assumptions.map((code) => (
          <li key={code}>{labelForCode(code)}</li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Story facts
// ---------------------------------------------------------------------------

function StoryFacts({
  view,
  cite,
  date,
  asOf,
}: {
  view: StoryFactsView;
  cite: CiteFn;
  date: DateFn;
  asOf: string;
}) {
  const pastDue =
    view.forecast?.finishDate &&
    view.dueDate &&
    view.forecast.finishDate > view.dueDate
      ? calendarDaysBetween(view.dueDate, view.forecast.finishDate)
      : null;
  return (
    <div className="ev-view" data-view="story-facts">
      <p className="ev-title">
        {cite(view.storyKey)} {view.title}
      </p>
      <dl className="ev-grid">
        <div className="ev-cell">
          <dt>status</dt>
          <dd>{view.status?.replace(/_/g, " ") ?? "-"}</dd>
        </div>
        <div className="ev-cell">
          <dt>owner</dt>
          <dd>
            {view.assigneeName ?? view.assigneeId ?? "-"}
            {view.assigneeName && view.assigneeId && (
              <> · {cite(view.assigneeId)}</>
            )}
          </dd>
        </div>
        <div className="ev-cell">
          <dt>epic</dt>
          <dd>{view.epicKey ? cite(view.epicKey) : "-"}</dd>
        </div>
        <div className="ev-cell">
          <dt>due</dt>
          <dd>{date(view.dueDate)}</dd>
        </div>
        <div className="ev-cell">
          <dt>forecast</dt>
          <dd>
            {view.forecast === null ? (
              <span className="fact-null">not in this answer</span>
            ) : view.forecast.finishDate !== null ? (
              <>
                {date(view.forecast.finishDate)}
                {pastDue !== null && (
                  <span className="delta delta-risk"> +{pastDue}d past due</span>
                )}
              </>
            ) : (
              <span className="fact-null">not available</span>
            )}
          </dd>
        </div>
        <div className="ev-cell">
          <dt>estimate</dt>
          <dd>{view.estimateDays !== null ? `${view.estimateDays}d` : "-"}</dd>
        </div>
        {view.startedAt !== null && (
          <div className="ev-cell">
            <dt>started</dt>
            <dd>{date(view.startedAt)}</dd>
          </div>
        )}
        {view.elapsedWorkingDays !== null && (
          <div className="ev-cell">
            <dt>elapsed</dt>
            <dd>{view.elapsedWorkingDays} working days (as of {date(asOf)})</dd>
          </div>
        )}
        {view.completedAt !== null && (
          <div className="ev-cell">
            <dt>completed</dt>
            <dd>{date(view.completedAt)}</dd>
          </div>
        )}
      </dl>
      {view.forecast !== null && (
        <CaveatLines
          completeness={view.forecast.completeness}
          assumptions={view.forecast.assumptions}
          reasons={view.forecast.reasons.map((code) => ({ code }))}
        />
      )}
      {view.directBlockers.length > 0 && (
        <p className="ev-deps">
          <span aria-hidden="true">◂</span> waits on{" "}
          {view.directBlockers.map((ref, index) => (
            <span key={ref.key}>
              {index > 0 && ", "}
              {cite(ref.key)}
              {ref.status !== null && ref.status !== "done" && (
                <> ({ref.status.replace(/_/g, " ")})</>
              )}
            </span>
          ))}
        </p>
      )}
      {view.directDependents.length > 0 && (
        <p className="ev-deps">
          <span aria-hidden="true">▸</span> blocks{" "}
          {view.directDependents.map((ref, index) => (
            <span key={ref.key}>
              {index > 0 && ", "}
              {cite(ref.key)}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Epic comparison
// ---------------------------------------------------------------------------

function EpicComparison({
  view,
  cite,
  date,
}: {
  view: EpicComparisonView;
  cite: CiteFn;
  date: DateFn;
}) {
  return (
    <div className="ev-view" data-view="epic-comparison">
      <table className="ev-table">
        <thead>
          <tr>
            <th scope="col">epic</th>
            <th scope="col">done</th>
            <th scope="col">in progress</th>
            <th scope="col">blocked</th>
            <th scope="col">no estimate</th>
            <th scope="col">target</th>
          </tr>
        </thead>
        <tbody>
          {view.rows.map((row) => (
            <tr key={row.key}>
              <th scope="row">
                {cite(row.key)} {row.name}
              </th>
              <td>
                {row.percentComplete}% · {row.done}/{row.total}
              </td>
              <td>{row.inProgress}</td>
              <td>{row.blocked}</td>
              <td>{row.unestimated}</td>
              <td>{date(row.targetDate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="ev-note">
        Counts come from the program store; epics are listed in store order.
      </p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Dependency chain
// ---------------------------------------------------------------------------

function DepDirection({
  heading,
  rootKey,
  nodes,
  unresolved,
  cite,
  date,
  asOf,
}: {
  heading: string;
  rootKey: string;
  nodes: DepNode[];
  unresolved: string[];
  cite: CiteFn;
  date: DateFn;
  asOf: string;
}) {
  return (
    <div className="ev-dep-direction">
      <p className="ev-dep-heading">
        {cite(rootKey)} {heading}
      </p>
      {nodes.length === 0 ? (
        <p className="fact-null">none</p>
      ) : (
        <ul className="ev-dep-tree">
          {nodes.map((node) => (
            <li
              key={node.key}
              style={{ paddingLeft: `${(node.depth - 1) * 1.1}rem` }}
            >
              <span aria-hidden="true">└ </span>
              {cite(node.key)} {node.title}
              {node.status !== null && (
                <span className="ev-dep-status">
                  {" "}
                  · {node.status.replace(/_/g, " ")}
                </span>
              )}
              {node.dueDate !== null && (
                <span className="ev-dep-status">
                  {" "}
                  · due {date(node.dueDate)}
                  {node.status !== "done" && node.dueDate < asOf && (
                    <span className="delta delta-risk"> past due</span>
                  )}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {unresolved.length > 0 && (
        <p className="ev-dep-unresolved">
          Unresolved:{" "}
          {unresolved.map((key, index) => (
            <span key={key}>
              {index > 0 && ", "}
              {cite(key)}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

function Dependencies({
  view,
  cite,
  date,
  asOf,
}: {
  view: DependenciesView;
  cite: CiteFn;
  date: DateFn;
  asOf: string;
}) {
  return (
    <div className="ev-view" data-view="dependencies">
      {view.blockers !== null && (
        <DepDirection
          heading="waits on (upstream, must finish first)"
          rootKey={view.rootKey}
          nodes={view.blockers.nodes}
          unresolved={view.blockers.unresolved}
          cite={cite}
          date={date}
          asOf={asOf}
        />
      )}
      {view.dependents !== null && (
        <DepDirection
          heading="blocks (downstream, waiting on it)"
          rootKey={view.rootKey}
          nodes={view.dependents.nodes}
          unresolved={view.dependents.unresolved}
          cite={cite}
          date={date}
          asOf={asOf}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Scenario before/after
// ---------------------------------------------------------------------------

function BeforeAfterRowView({
  row,
  cite,
  date,
}: {
  row: BeforeAfterRow;
  cite: CiteFn;
  date: DateFn;
}) {
  return (
    <li className="ev-ba-row">
      <div className="ev-ba-head">
        <span className={row.isMilestone ? "ev-ba-milestone" : undefined}>
          {cite(row.key)}
        </span>
        {row.primary !== null ? (
          <span className="ev-ba-move">
            {row.primary.lowerBound && "≥ "}
            {row.primary.isDate ? date(row.primary.before) : row.primary.before}
            {" → "}
            {row.primary.lowerBound && "≥ "}
            {row.primary.isDate ? date(row.primary.after) : row.primary.after}
          </span>
        ) : (
          <span className="fact-null">field changes only</span>
        )}
        {row.moveDays !== null && (
          <span
            className={`delta${row.moveDays > 0 ? " delta-risk" : ""}`}
          >
            {row.moveDays > 0 ? "+" : ""}
            {row.moveDays}d
          </span>
        )}
        {row.primary?.lowerBound && (
          <span className="ev-lower-bound">lower bound only</span>
        )}
      </div>
      {row.secondary.length > 0 && (
        <ul className="ev-ba-secondary">
          {row.secondary.map((field) => (
            <li key={field.label}>
              {field.label}:{" "}
              {field.lowerBound && "≥ "}
              {field.isDate ? date(field.before, "none") : (field.before ?? "none")}
              {" → "}
              {field.lowerBound && "≥ "}
              {field.isDate ? date(field.after, "none") : (field.after ?? "none")}
              {field.lowerBound && (
                <span className="ev-lower-bound"> lower bound only</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function BeforeAfter({
  view,
  cite,
  date,
}: {
  view: BeforeAfterView;
  cite: CiteFn;
  date: DateFn;
}) {
  return (
    <div className="ev-view" data-view="before-after">
      {view.changeLines.length > 0 && (
        <div className="ev-ba-changes">
          <p className="ev-subhead">Changes evaluated</p>
          <ul>
            {view.changeLines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      {view.absorbed ? (
        <p className="ev-absorbed">
          Absorbed: nothing moves relative to baseline - no story forecast
          and no milestone forecast changes.
        </p>
      ) : (
        <>
          {view.milestoneRows.length > 0 && (
            <>
              <p className="ev-subhead">Milestones</p>
              <ul className="ev-ba-list">
                {view.milestoneRows.map((row) => (
                  <BeforeAfterRowView key={row.key} row={row} cite={cite} date={date} />
                ))}
              </ul>
            </>
          )}
          {view.storyRows.length > 0 && (
            <>
              <p className="ev-subhead">Stories that move</p>
              <ul className="ev-ba-list">
                {view.storyRows.map((row) => (
                  <BeforeAfterRowView key={row.key} row={row} cite={cite} date={date} />
                ))}
              </ul>
            </>
          )}
        </>
      )}
      {view.notes.length > 0 && (
        <ul className="ev-ba-notes">
          {view.notes.map((note, index) => (
            <li key={index}>
              Note on {cite(note.key)}: {note.detail}
              {note.code && <> ({labelForCode(note.code)})</>}
            </li>
          ))}
        </ul>
      )}
      {view.proposal !== null && (
        <p className="ev-proposal">
          Created proposal {cite(view.proposal.id)}
          {view.proposal.status !== null && <> · {view.proposal.status}</>}
          {view.proposal.baseRevision !== null && (
            <> · base revision {view.proposal.baseRevision}</>
          )}
          . An approver must apply it; nothing has changed yet.
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Milestone forecasts
// ---------------------------------------------------------------------------

function MilestoneForecasts({
  view,
  cite,
  date,
}: {
  view: MilestoneForecastsView;
  cite: CiteFn;
  date: DateFn;
}) {
  return (
    <div className="ev-view" data-view="milestone-forecasts">
      <ul className="ev-milestones">
        {view.rows.map((row) => (
          <li key={row.id} className="ev-milestone">
            <div className="ev-ba-head">
              <span className="ev-ba-milestone">{cite(row.id)}</span>
              <span
                className={`milestone-state${
                  row.state === "late" || row.state === "late_more_unknown"
                    ? " milestone-state-late"
                    : row.state === "unknown"
                      ? " milestone-state-unknown"
                      : ""
                }`}
              >
                {row.stateLabel}
              </span>
            </div>
            <dl className="ev-grid">
              <div className="ev-cell">
                <dt>target</dt>
                <dd>{date(row.targetDate)}</dd>
              </div>
              <div className="ev-cell">
                <dt>forecast</dt>
                <dd>
                  {row.projectedFinish !== null ? (
                    <>
                      {date(row.projectedFinish)}
                      {row.slipDays !== null && row.slipDays !== 0 && (
                        <span
                          className={`delta${row.slipDays > 0 ? " delta-risk" : ""}`}
                        >
                          {row.slipDays > 0
                            ? ` +${row.slipDays}d`
                            : ` ${Math.abs(row.slipDays)}d early`}
                        </span>
                      )}
                    </>
                  ) : (
                    <span className="fact-null">not available</span>
                  )}
                </dd>
              </div>
              {row.knownWorkFinish !== null && row.projectedFinish === null && (
                <div className="ev-cell">
                  <dt>earliest</dt>
                  <dd>
                    ≥ {date(row.knownWorkFinish)}
                    <span className="ev-lower-bound">
                      {" "}
                      from known work only
                    </span>
                  </dd>
                </div>
              )}
            </dl>
            <CaveatLines
              completeness={row.completeness}
              assumptions={row.assumptions}
              reasons={row.reasons.map((r) => ({
                code: r.code,
                storyKeys: r.storyKeys,
              }))}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Critical path
// ---------------------------------------------------------------------------

function CriticalPath({
  view,
  cite,
}: {
  view: CriticalPathView;
  cite: CiteFn;
}) {
  return (
    <div className="ev-view" data-view="critical-path">
      <p className="ev-cp-chain">
        {view.keys.length === 0 ? (
          <span className="fact-null">No critical items.</span>
        ) : (
          view.keys.map((key, index) => (
            <span key={key}>
              {index > 0 && <span aria-hidden="true"> → </span>}
              {cite(key)}
            </span>
          ))
        )}
      </p>
      {view.slack.length > 0 && (
        <p className="ev-note">
          Slack on dependencies:{" "}
          {view.slack.map((entry, index) => (
            <span key={entry.key}>
              {index > 0 && ", "}
              {cite(entry.key)} {entry.slackDays}d
            </span>
          ))}
        </p>
      )}
      {view.noDuration.length > 0 && (
        <p className="ev-note">
          <span aria-hidden="true">○</span> no duration for{" "}
          {view.noDuration.map((key, index) => (
            <span key={key}>
              {index > 0 && ", "}
              {cite(key)}
            </span>
          ))}{" "}
          ({labelForCode("missing_remaining_effort")})
        </p>
      )}
      <p className="ev-cp-note">{view.note}</p>
      {view.assumptions.length > 0 && (
        <ul className="ev-caveat-list">
          {view.assumptions.map((code) => (
            <li key={code}>{labelForCode(code)}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
