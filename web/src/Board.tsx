import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, fetchHistory } from "./api";
import {
  attentionItems,
  attentionStoryKeys,
  groupActivity,
  milestoneState,
  MILESTONE_STATE_LABELS,
  programSummary,
  timelinePercent,
  timelineScale,
  type AttentionItem,
  type MilestoneState,
  type TimelineScale,
} from "./boardLib";
import { labelForCode, minutesAsDays } from "./lib";
import type {
  BoardData,
  BoardEpic,
  BoardStory,
  Completeness,
  HistoryEvent,
  MilestoneForecast,
} from "./types";

interface BoardProps {
  board: BoardData | null;
  boardError: string | null;
  onRefresh: () => void;
  onSessionLost: (reason: string) => void;
  active: boolean;
  /** Records cited by the Copilot's selected answer (RC1-720): their rows
   * get a blue "cited" marker - blue as look-here, never a status. */
  citedKeys?: Set<string>;
}

/** Program board (RC1-718): overview first - milestone states, needs
 * attention (risks vs data gaps), then collapsible epics and readable
 * activity. Every date is the deterministic engine's; incomplete forecasts
 * stay incomplete and lower bounds stay labeled (docs/ui-decisions.md). */
const NO_CITED = new Set<string>();

export default function Board({
  board,
  boardError,
  onRefresh,
  onSessionLost,
  active,
  citedKeys = NO_CITED,
}: BoardProps) {
  const [events, setEvents] = useState<HistoryEvent[] | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [epicView, setEpicView] = useState<"timeline" | "table">("timeline");

  const refreshHistory = useCallback(() => {
    fetchHistory({ limit: 12 })
      .then((payload) => {
        setEvents(payload.events);
        setHistoryError(null);
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          onSessionLost("Your session expired - log in again.");
          return;
        }
        setHistoryError(error instanceof ApiError ? error.message : String(error));
      });
  }, [onSessionLost]);

  useEffect(() => {
    if (active) refreshHistory();
  }, [active, refreshHistory, board?.state_revision]);

  const attention = useMemo(
    () => (board ? attentionItems(board) : { risks: [], gaps: [] }),
    [board],
  );
  const highlighted = useMemo(
    () => (board ? attentionStoryKeys(board) : new Set<string>()),
    [board],
  );
  const scale = useMemo(() => (board ? timelineScale(board) : null), [board]);

  if (boardError) {
    return (
      <div className="board">
        <p className="pane-error" role="alert">
          {boardError}
        </p>
        <button className="btn" onClick={onRefresh}>
          Retry
        </button>
      </div>
    );
  }
  if (!board) {
    return <div className="board board-loading">Loading program board…</div>;
  }

  return (
    <div className="board">
      <header className="board-overview">
        <div className="board-overview-head">
          <h2>Program overview</h2>
          <button className="btn btn-quiet" onClick={onRefresh}>
            Refresh
          </button>
        </div>
        <p className="board-summary">{programSummary(board)}</p>
        <p className="board-provenance">
          As of {board.as_of_date} · revision {board.state_revision} · dates
          computed by the scheduling engine, not the AI
        </p>
      </header>

      <section className="board-section" aria-label="Milestone forecasts">
        <h3 className="section-label">Milestones</h3>
        <div className="milestone-cards">
          {board.milestones.map((milestone) => (
            <MilestoneCard key={milestone.id} milestone={milestone} />
          ))}
        </div>
        <p className="board-note">
          Four states: <strong>On track</strong> · <strong>Late</strong> ·{" "}
          <strong>Unknown</strong> (data missing, not late) ·{" "}
          <strong>Late, more unknown</strong> (known work alone already misses
          the target)
        </p>
      </section>

      {(attention.risks.length > 0 || attention.gaps.length > 0) && (
        <section className="board-section" aria-label="Needs attention">
          <h3 className="section-label">Needs attention</h3>
          <div className="attention-columns">
            <AttentionList
              title={`Risks · ${attention.risks.length}`}
              titleClass="attention-title-risk"
              heading="Issue"
              items={attention.risks}
            />
            <AttentionList
              title={`Data gaps · ${attention.gaps.length}`}
              titleClass="attention-title-gap"
              heading="Missing"
              items={attention.gaps}
            />
          </div>
        </section>
      )}

      <section className="board-section" aria-label="Epics">
        <div className="section-row">
          <h3 className="section-label">Epics</h3>
          <div className="view-toggle" role="group" aria-label="Epic view">
            {(["timeline", "table"] as const).map((view) => (
              <button
                key={view}
                className={`view-toggle-btn${epicView === view ? " view-toggle-active" : ""}`}
                aria-pressed={epicView === view}
                onClick={() => setEpicView(view)}
              >
                {view}
              </button>
            ))}
          </div>
        </div>
        {board.epics.map((epic) => (
          <EpicSection
            key={epic.key}
            epic={epic}
            view={epicView}
            scale={scale}
            highlighted={highlighted}
            cited={citedKeys}
          />
        ))}
        {epicView === "timeline" && scale && (
          <>
            <p className="timeline-legend">
              <span className="legend-swatch legend-critical" aria-hidden="true" />{" "}
              on dependency-only critical path{" "}
              <span className="legend-swatch legend-forecast" aria-hidden="true" />{" "}
              forecast <span className="legend-tick" aria-hidden="true" /> due
              date
            </p>
            <p className="board-note">
              Bars show the capacity-constrained forecast. The blue fill marks
              zero slack on dependencies only; under shared capacity that is
              not a guarantee that a slip elsewhere is harmless.
            </p>
          </>
        )}
      </section>

      <section className="board-section" aria-label="Recent activity">
        <h3 className="section-label">Recent activity</h3>
        {historyError && <p className="pane-error">{historyError}</p>}
        {events && events.length === 0 && (
          <p className="board-empty">No history events.</p>
        )}
        {events && events.length > 0 && (
          <ul className="history-list">
            {groupActivity(events).map((group) => (
              <li key={group.headline.id}>
                <span className="history-time">
                  {group.headline.occurred_at.slice(0, 16).replace("T", " ")}
                </span>{" "}
                <span className="history-sentence">{group.sentence}</span>
                {group.folded.length > 0 && (
                  <details className="history-raw">
                    <summary>
                      {group.folded.length} raw event
                      {group.folded.length === 1 ? "" : "s"}
                    </summary>
                    <ul>
                      {group.folded.map((raw) => (
                        <li key={raw.id}>
                          {raw.entity_key} {raw.event_type.replace(/_/g, " ")}
                          {raw.field !== null &&
                            ` · ${raw.field}: ${raw.old_value ?? "-"} → ${raw.new_value ?? "-"}`}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <details className="tech-details">
        <summary>Technical details</summary>
        <dl className="fact-object">
          <div className="fact-row">
            <dt>as of</dt>
            <dd className="fact-literal">{board.as_of_date}</dd>
          </div>
          <div className="fact-row">
            <dt>state revision</dt>
            <dd className="fact-literal">{board.state_revision}</dd>
          </div>
          <div className="fact-row">
            <dt>critical path</dt>
            <dd>
              {board.critical_path.critical_keys.join(" → ") || "none"} ·{" "}
              {board.critical_path.note}
            </dd>
          </div>
          {board.critical_path.assumptions.length > 0 && (
            <div className="fact-row">
              <dt>path assumptions</dt>
              <dd>{board.critical_path.assumptions.map(labelForCode).join("; ")}</dd>
            </div>
          )}
          {board.cycles.length > 0 && (
            <div className="fact-row">
              <dt>dependency cycles</dt>
              <dd>{board.cycles.join(", ")}</dd>
            </div>
          )}
          <div className="fact-row">
            <dt>not in payload</dt>
            <dd>
              fixture seed, data digest, and schema version are not part of
              the board payload yet; they are shown here once the API carries
              them rather than computed in the UI
            </dd>
          </div>
        </dl>
      </details>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Milestones
// ---------------------------------------------------------------------------

const STATE_CLASS: Record<MilestoneState, string> = {
  on_track: "milestone-state-ok",
  late: "milestone-state-late",
  unknown: "milestone-state-unknown",
  late_more_unknown: "milestone-state-late",
};

function MilestoneCard({ milestone }: { milestone: MilestoneForecast }) {
  const state = milestoneState(milestone);
  const slip = milestone.slip_days;
  return (
    <div className="milestone-card">
      <div className="milestone-title">
        <strong>{milestone.id}</strong> · {milestone.name}
        <span className={`milestone-state ${STATE_CLASS[state]}`}>
          {MILESTONE_STATE_LABELS[state]}
        </span>
      </div>
      <dl className="milestone-facts">
        <div className="milestone-fact">
          <dt>Target</dt>
          <dd>{milestone.target_date ?? "none"}</dd>
        </div>
        <div className="milestone-fact">
          <dt>Forecast</dt>
          <dd>
            {milestone.projected_finish ? (
              <>
                {milestone.projected_finish}
                {slip !== null && slip !== 0 && (
                  <span className={slip > 0 ? "delta delta-risk" : "delta"}>
                    {slip > 0 ? `+${slip}d` : `${-slip}d early`}
                  </span>
                )}
              </>
            ) : (
              "not available"
            )}
          </dd>
        </div>
        {milestone.projected_finish === null && (
          <div className="milestone-fact">
            <dt>Earliest</dt>
            <dd>
              {milestone.known_work_finish
                ? `≥ ${milestone.known_work_finish}, from known work only`
                : "unknown"}
            </dd>
          </div>
        )}
        <div className="milestone-fact">
          <dt>Evidence</dt>
          <dd>
            <EvidenceLine
              completeness={milestone.completeness}
              assumptions={milestone.assumptions}
              reasons={milestone.reasons.map(
                (reason) =>
                  `${labelForCode(reason.code)}: ${reason.story_keys.join(", ")}`,
              )}
            />
          </dd>
        </div>
      </dl>
    </div>
  );
}

/** Evidence completeness as a shape plus words - never color alone.
 * ● complete · ◐ relies on assumptions · ○ incomplete. */
function EvidenceLine({
  completeness,
  assumptions,
  reasons,
}: {
  completeness: Completeness | null;
  assumptions: string[];
  reasons: string[];
}) {
  if (completeness === "complete") {
    return (
      <span className="evidence evidence-complete">
        <span aria-hidden="true">●</span> complete
      </span>
    );
  }
  if (completeness === "assumption_dependent") {
    return (
      <span className="evidence" title={assumptions.map(labelForCode).join("; ")}>
        <span aria-hidden="true">◐</span> relies on {assumptions.length}{" "}
        assumption{assumptions.length === 1 ? "" : "s"}
      </span>
    );
  }
  if (completeness === "incomplete") {
    return (
      <span className="evidence" title={reasons.join("; ")}>
        <span aria-hidden="true">○</span>{" "}
        {reasons.length > 0 ? reasons.join("; ") : "incomplete"}
      </span>
    );
  }
  return null;
}

// ---------------------------------------------------------------------------
// Needs attention
// ---------------------------------------------------------------------------

function AttentionList({
  title,
  titleClass,
  heading,
  items,
}: {
  title: string;
  titleClass: string;
  heading: string;
  items: AttentionItem[];
}) {
  return (
    <div className="attention-list">
      <h4 className={`attention-title ${titleClass}`}>{title}</h4>
      {items.length === 0 ? (
        <p className="board-empty">None.</p>
      ) : (
        <table className="attention-table">
          <thead>
            <tr>
              <th scope="col">{heading}</th>
              <th scope="col">Owner</th>
              <th scope="col">Hits</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={index}>
                <td>
                  {item.text}
                  {item.storyKeys.length > 0 && (
                    <span className="attention-keys">
                      {" "}
                      · {item.storyKeys.join(", ")}
                    </span>
                  )}
                </td>
                <td>{item.owners.join(", ") || "-"}</td>
                <td>{item.milestoneIds.join(" ") || "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Epics
// ---------------------------------------------------------------------------

function EpicSection({
  epic,
  view,
  scale,
  highlighted,
  cited,
}: {
  epic: BoardEpic;
  view: "timeline" | "table";
  scale: TimelineScale | null;
  highlighted: Set<string>;
  cited: Set<string>;
}) {
  const attentionCount = epic.stories.filter((s) => highlighted.has(s.key)).length;
  const citedCount = epic.stories.filter((s) => cited.has(s.key)).length;
  const [open, setOpen] = useState(attentionCount > 0);
  const [showQuiet, setShowQuiet] = useState(false);

  const done = epic.rollup.status_counts.done ?? 0;
  const summary = (
    <>
      <span className="epic-key">{epic.key}</span> · {epic.name}
      <span className="epic-meta">
        {epic.owner_name ?? epic.owner_id ?? "unowned"} · target{" "}
        {epic.target_date ?? "none"} · {done}/{epic.rollup.stories_total} done
        {attentionCount > 0
          ? ` · ${attentionCount} attention item${attentionCount === 1 ? "" : "s"}`
          : " · no attention items"}
      </span>
      {citedCount > 0 && (
        <span
          className="chip chip-cited"
          title="Cited by the selected Copilot answer"
        >
          ◆ {citedCount} cited
        </span>
      )}
    </>
  );

  if (!open) {
    return (
      <div className="epic epic-collapsed">
        <button
          className="epic-toggle"
          aria-expanded={false}
          onClick={() => setOpen(true)}
        >
          <span className="disclosure" aria-hidden="true">
            ▸
          </span>{" "}
          {summary}
        </button>
      </div>
    );
  }

  // Timeline mode spotlights attention, critical-path, and Copilot-cited
  // stories, folding the rest behind a disclosure - unless nothing
  // qualifies, in which case an expanded epic simply shows all of its
  // stories. Cited stories join the spotlight so a citation highlight is
  // never hidden behind the fold.
  const spotlight = epic.stories.filter(
    (s) =>
      highlighted.has(s.key) || s.forecast.on_critical_path || cited.has(s.key),
  );
  const folding = view === "timeline" && spotlight.length > 0;
  const quiet = folding
    ? epic.stories.filter((s) => !spotlight.includes(s))
    : [];
  const shown = folding && !showQuiet ? spotlight : epic.stories;

  return (
    <section className="epic" aria-label={`Epic ${epic.key}`}>
      <header className="epic-header">
        <button
          className="epic-toggle"
          aria-expanded={true}
          onClick={() => setOpen(false)}
        >
          <span className="disclosure" aria-hidden="true">
            ▾
          </span>{" "}
          {summary}
        </button>
        <div
          className="epic-progress"
          role="img"
          aria-label={`${epic.rollup.percent_complete}% complete`}
        >
          <div
            className="epic-progress-fill"
            style={{ width: `${epic.rollup.percent_complete}%` }}
          />
        </div>
      </header>
      {view === "table" ? (
        <StoryTable stories={epic.stories} cited={cited} />
      ) : (
        <>
          {scale && <MonthAxis scale={scale} />}
          {shown.length === 0 && (
            <p className="board-empty">No stories to spotlight.</p>
          )}
          {shown.map((story) => (
            <TimelineRow
              key={story.key}
              story={story}
              scale={scale}
              cited={cited.has(story.key)}
            />
          ))}
          {quiet.length > 0 && (
            <button
              className="epic-more"
              aria-expanded={showQuiet}
              onClick={() => setShowQuiet((v) => !v)}
            >
              <span className="disclosure" aria-hidden="true">
                {showQuiet ? "▾" : "▸"}
              </span>{" "}
              {quiet.length} more stor{quiet.length === 1 ? "y" : "ies"}, no
              attention items
            </button>
          )}
        </>
      )}
    </section>
  );
}

function MonthAxis({ scale }: { scale: TimelineScale }) {
  return (
    <div className="timeline-axis" aria-hidden="true">
      {scale.ticks.map((tick) => (
        <span
          key={`${tick.label}-${tick.percent}`}
          className="timeline-month"
          style={{ left: `${tick.percent}%` }}
        >
          {tick.label}
        </span>
      ))}
    </div>
  );
}

function TimelineRow({
  story,
  scale,
  cited = false,
}: {
  story: BoardStory;
  scale: TimelineScale | null;
  cited?: boolean;
}) {
  const f = story.forecast;
  const start = f.start_date && scale ? timelinePercent(scale, f.start_date) : null;
  const finish = f.finish_date && scale ? timelinePercent(scale, f.finish_date) : null;
  const due = story.due_date && scale ? timelinePercent(scale, story.due_date) : null;
  const barTitle = [
    f.start_date && f.finish_date && `forecast ${f.start_date} → ${f.finish_date}`,
    story.due_date && `due ${story.due_date}`,
    f.on_critical_path &&
      `on the dependency-only critical path (slack ${f.slack_days ?? "?"}d)`,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className={`timeline-row${cited ? " row-cited" : ""}`}>
      <div className="timeline-label">
        <EvidenceLine
          completeness={story.status === "done" ? "complete" : f.completeness}
          assumptions={f.assumptions}
          reasons={f.reasons.map(labelForCode)}
        />{" "}
        <span className="story-key">{story.key}</span> {story.title}
        {cited && (
          <span
            className="chip chip-cited"
            title="Cited by the selected Copilot answer"
          >
            ◆ cited
          </span>
        )}
        <span className="timeline-status">
          {story.status.replace(/_/g, " ")}
          {f.forecast_beyond_due && (
            <span className="delta delta-risk"> past due</span>
          )}
        </span>
      </div>
      <div className="timeline-track" title={barTitle}>
        {start !== null && finish !== null ? (
          <>
            <div
              className={`timeline-bar${
                story.status === "done"
                  ? " timeline-bar-done"
                  : f.on_critical_path
                    ? " timeline-bar-critical"
                    : ""
              }`}
              style={{
                left: `${start}%`,
                width: `${Math.max(finish - start, 0.8)}%`,
              }}
            />
            {/* The date sits beside the bar, not inside it: narrow bars
                would otherwise clip their own label. */}
            <span
              className="timeline-date"
              style={
                finish < 80
                  ? { left: `${Math.max(finish, start + 0.8)}%` }
                  : { right: `${100 - start}%` }
              }
            >
              {f.finish_date}
            </span>
          </>
        ) : (
          <span className="timeline-nobar">
            no forecast
            {f.reasons.length > 0 && `: ${f.reasons.map(labelForCode).join("; ")}`}
          </span>
        )}
        {due !== null && (
          <span
            className={`timeline-due${f.forecast_beyond_due ? " timeline-due-risk" : ""}`}
            style={{ left: `${due}%` }}
            title={`due ${story.due_date}`}
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Table view (full detail, carried over from RC1-710)
// ---------------------------------------------------------------------------

function StoryTable({
  stories,
  cited,
}: {
  stories: BoardStory[];
  cited: Set<string>;
}) {
  return (
    <table className="story-table">
      <thead>
        <tr>
          <th scope="col">story</th>
          <th scope="col">status</th>
          <th scope="col">assignee</th>
          <th scope="col">est</th>
          <th scope="col">remaining</th>
          <th scope="col">due</th>
          <th scope="col">forecast finish</th>
          <th scope="col">deps</th>
        </tr>
      </thead>
      <tbody>
        {stories.map((story) => (
          <StoryRow key={story.key} story={story} cited={cited.has(story.key)} />
        ))}
      </tbody>
    </table>
  );
}

function StoryRow({ story, cited }: { story: BoardStory; cited: boolean }) {
  const forecast = story.forecast;
  const unresolved = new Set(story.unresolved_blockers);
  return (
    <tr className={cited ? "row-cited" : undefined}>
      <td>
        <span className="story-key">{story.key}</span> {story.title}
        {cited && (
          <span
            className="chip chip-cited"
            title="Cited by the selected Copilot answer"
          >
            ◆ cited
          </span>
        )}
        {forecast.on_critical_path && (
          <span
            className="chip chip-cp"
            title={`On the dependency-only critical path (slack ${forecast.slack_days ?? "?"}d)`}
          >
            critical path
          </span>
        )}
      </td>
      <td>
        {story.status.replace(/_/g, " ")}
        {forecast.overdue_at_as_of && <span className="delta delta-risk"> overdue</span>}
      </td>
      <td>{story.assignee_name ?? story.assignee_id ?? "-"}</td>
      <td>
        {story.estimate_days !== null ? (
          `${story.estimate_days}d`
        ) : (
          <span className="delta delta-risk">none</span>
        )}
      </td>
      <td>
        {forecast.remaining_minutes !== null
          ? `${minutesAsDays(forecast.remaining_minutes)}${
              forecast.remaining_source ? ` (${forecast.remaining_source.replace(/_/g, " ")})` : ""
            }`
          : "-"}
      </td>
      <td>{story.due_date ?? "-"}</td>
      <td>
        {story.status === "done" ? (
          "done"
        ) : forecast.finish_date ? (
          <>
            {forecast.finish_date}
            {forecast.forecast_beyond_due && (
              <span className="delta delta-risk"> past due</span>
            )}{" "}
            <EvidenceLine
              completeness={forecast.completeness}
              assumptions={forecast.assumptions}
              reasons={forecast.reasons.map(labelForCode)}
            />
          </>
        ) : (
          <EvidenceLine
            completeness="incomplete"
            assumptions={[]}
            reasons={forecast.reasons.map(labelForCode)}
          />
        )}
      </td>
      <td>
        {story.blockers.length === 0 && story.dependents.length === 0 ? (
          "-"
        ) : (
          <span
            className="deps"
            title={[
              story.blockers.length > 0 &&
                `blocked by: ${story.blockers
                  .map((b) => (unresolved.has(b) ? `${b} (unresolved)` : b))
                  .join(", ")}`,
              story.dependents.length > 0 &&
                `blocks: ${story.dependents.join(", ")}`,
            ]
              .filter(Boolean)
              .join(" · ")}
          >
            {story.blockers.length > 0 && (
              <span
                className={
                  unresolved.size > 0 ? "dep-count dep-unresolved" : "dep-count"
                }
              >
                ◀ {story.blockers.length}
              </span>
            )}
            {story.dependents.length > 0 && (
              <span className="dep-count">▶ {story.dependents.length}</span>
            )}
          </span>
        )}
      </td>
    </tr>
  );
}
