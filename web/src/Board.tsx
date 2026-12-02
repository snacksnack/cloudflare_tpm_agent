import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchHistory } from "./api";
import { labelForCode, minutesAsDays } from "./lib";
import type { BoardData, BoardStory, HistoryEvent, MilestoneForecast } from "./types";

interface BoardProps {
  board: BoardData | null;
  boardError: string | null;
  onRefresh: () => void;
  onSessionLost: (reason: string) => void;
  active: boolean;
}

/** Program board (RC1-710): epics with stories, status, dates, dependency
 * indicators, and the deterministic forecast - incomplete data and the
 * assumptions behind every produced date are shown, never hidden. */
export default function Board({
  board,
  boardError,
  onRefresh,
  onSessionLost,
  active,
}: BoardProps) {
  const [events, setEvents] = useState<HistoryEvent[] | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);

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
      <div className="board-toolbar">
        <span className="chip chip-quiet">
          as of {board.as_of_date} · revision {board.state_revision}
        </span>
        <button className="btn btn-quiet" onClick={onRefresh}>
          Refresh
        </button>
      </div>

      <section className="milestones" aria-label="Milestone forecasts">
        <h3>Milestones</h3>
        <div className="milestone-cards">
          {board.milestones.map((milestone) => (
            <MilestoneCard key={milestone.id} milestone={milestone} />
          ))}
        </div>
        <p className="board-note" title={board.critical_path.assumptions.map(labelForCode).join("; ")}>
          Critical path ({board.critical_path.critical_keys.join(", ") || "none"}):{" "}
          {board.critical_path.note}
        </p>
      </section>

      {(board.overcommitment.length > 0 ||
        Object.keys(board.unknown_work_by_assignee).length > 0) && (
        <section className="board-warnings" aria-label="Capacity warnings">
          {board.overcommitment.map((entry) => (
            <p className="warning" key={entry.assignee}>
              <strong>{entry.assignee}</strong> cannot finish{" "}
              {minutesAsDays(entry.remaining_minutes_total)} of remaining work
              within the capacity calendar (
              {entry.unfinished.map((u) => u.key).join(", ")}).
            </p>
          ))}
          {Object.entries(board.unknown_work_by_assignee).map(
            ([assignee, keys]) => (
              <p className="warning warning-soft" key={assignee}>
                <strong>{assignee}</strong> has work with unknown remaining
                effort ({keys.join(", ")}); their other forecasts assume no
                competing work from it.
              </p>
            ),
          )}
        </section>
      )}

      {board.epics.map((epic) => (
        <section className="epic" key={epic.key} aria-label={`Epic ${epic.key}`}>
          <header className="epic-header">
            <h3>
              {epic.key} · {epic.name}
            </h3>
            <span className={`badge status status-${epic.status}`}>
              {epic.status.replace(/_/g, " ")}
            </span>
            <span className="epic-meta">
              {epic.owner_name ?? epic.owner_id ?? "unowned"} · target{" "}
              {epic.target_date ?? "-"} · {epic.rollup.percent_complete}% done (
              {epic.rollup.status_counts.done}/{epic.rollup.stories_total})
              {epic.rollup.unestimated_count > 0 &&
                ` · ${epic.rollup.unestimated_count} unestimated`}
              {epic.rollup.incomplete_forecasts > 0 &&
                ` · ${epic.rollup.incomplete_forecasts} without full forecast`}
            </span>
          </header>
          <table className="story-table">
            <thead>
              <tr>
                <th scope="col">story</th>
                <th scope="col">status</th>
                <th scope="col">assignee</th>
                <th scope="col">est</th>
                <th scope="col">due</th>
                <th scope="col">forecast finish</th>
                <th scope="col">deps</th>
              </tr>
            </thead>
            <tbody>
              {epic.stories.map((story) => (
                <StoryRow key={story.key} story={story} />
              ))}
            </tbody>
          </table>
        </section>
      ))}

      <section className="board-history" aria-label="Recent activity">
        <h3>Recent activity</h3>
        {historyError && <p className="pane-error">{historyError}</p>}
        {events && events.length === 0 && (
          <p className="diff-none">No history events.</p>
        )}
        {events && events.length > 0 && (
          <ul className="history-list">
            {events.map((event) => (
              <HistoryLine key={event.id} event={event} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function MilestoneCard({ milestone }: { milestone: MilestoneForecast }) {
  const slip = milestone.slip_days;
  return (
    <div className="milestone-card">
      <div className="milestone-title">
        <strong>{milestone.id}</strong> {milestone.name}
      </div>
      <div className="milestone-dates">
        target {milestone.target_date ?? "-"} ·{" "}
        {milestone.projected_finish ? (
          <>
            projected {milestone.projected_finish}
            {slip !== null && (
              <span
                className={`delta ${slip > 0 ? "delta-bad" : "delta-good"}`}
              >
                {slip > 0 ? `+${slip}d late` : slip < 0 ? `${slip}d early` : "on target"}
              </span>
            )}
          </>
        ) : milestone.known_work_finish ? (
          <span className="lower-bound">
            no full forecast - known work finishes {milestone.known_work_finish}{" "}
            at the earliest (lower bound)
          </span>
        ) : (
          <span className="lower-bound">no full forecast</span>
        )}
      </div>
      <CompletenessChip
        completeness={milestone.completeness}
        reasons={milestone.reasons.map(
          (reason) => `${labelForCode(reason.code)}: ${reason.story_keys.join(", ")}`,
        )}
        assumptions={milestone.assumptions}
      />
    </div>
  );
}

function CompletenessChip({
  completeness,
  reasons,
  assumptions,
}: {
  completeness: string | null;
  reasons: string[];
  assumptions: string[];
}) {
  if (completeness === "incomplete") {
    return (
      <span className="chip chip-incomplete" title={reasons.join("; ")}>
        incomplete data{reasons.length > 0 && `: ${reasons.join("; ")}`}
      </span>
    );
  }
  if (completeness === "assumption_dependent") {
    return (
      <span className="chip chip-assumed">
        assumes: {assumptions.map(labelForCode).join("; ")}
      </span>
    );
  }
  if (completeness === "complete") {
    return <span className="chip chip-complete">complete evidence</span>;
  }
  return null;
}

function StoryRow({ story }: { story: BoardStory }) {
  const forecast = story.forecast;
  const unresolved = new Set(story.unresolved_blockers);
  return (
    <tr className={forecast.on_critical_path ? "row-critical" : undefined}>
      <td>
        <span className="story-key">{story.key}</span> {story.title}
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
        <span className={`badge status status-${story.status}`}>
          {story.status.replace(/_/g, " ")}
        </span>
        {forecast.overdue_at_as_of && (
          <span className="chip chip-overdue">overdue</span>
        )}
      </td>
      <td>{story.assignee_name ?? story.assignee_id ?? "-"}</td>
      <td>
        {story.estimate_days !== null ? `${story.estimate_days}d` : (
          <span className="chip chip-incomplete">none</span>
        )}
      </td>
      <td className={forecast.forecast_beyond_due ? "cell-bad" : undefined}>
        {story.due_date ?? "-"}
      </td>
      <td>
        {story.status === "done" ? (
          "done"
        ) : forecast.finish_date ? (
          <>
            {forecast.finish_date}
            {forecast.forecast_beyond_due && (
              <span className="chip chip-overdue">past due</span>
            )}
            <CompletenessChip
              completeness={forecast.completeness}
              reasons={forecast.reasons.map(labelForCode)}
              assumptions={forecast.assumptions}
            />
          </>
        ) : (
          <span
            className="chip chip-incomplete"
            title={forecast.reasons.map(labelForCode).join("; ")}
          >
            no forecast: {forecast.reasons.map(labelForCode).join("; ") || "unknown"}
          </span>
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

function HistoryLine({ event }: { event: HistoryEvent }) {
  const detail =
    event.field !== null
      ? `${event.field}: ${event.old_value ?? "-"} -> ${event.new_value ?? "-"}`
      : event.new_value ?? "";
  return (
    <li>
      <span className="history-time">{event.occurred_at}</span>{" "}
      <strong>{event.entity_key}</strong> {event.event_type.replace(/_/g, " ")}
      {detail && <span className="history-detail"> · {detail}</span>}
      <span className="history-actor"> by {event.actor_name ?? event.actor_id}</span>
    </li>
  );
}
