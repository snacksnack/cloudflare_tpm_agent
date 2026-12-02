import { criticalPathMovement, labelForCode } from "./lib";
import type { EvalDiff } from "./types";

interface DiffImpactProps {
  diff: EvalDiff;
  // Critical-path membership under both runs. From a live evaluation these
  // are baseline/scenario critical_keys; proposals store them on impact
  // (RC1-710). Absent on proposals created before that.
  criticalPath?: { baseline: string[]; scenario: string[] };
}

const MILESTONE_FIELD_LABELS: Record<string, string> = {
  projected_finish: "projected finish",
  slip_days: "slip (days vs target)",
  known_work_finish: "known-work finish (lower bound)",
  completeness: "forecast completeness",
  target_date: "target date",
};

const ITEM_FIELD_LABELS: Record<string, string> = {
  finish_date: "forecast finish",
  start_date: "forecast start",
  completeness: "forecast completeness",
  overdue_at_as_of: "overdue now",
  forecast_beyond_due: "forecast beyond due date",
  due_date: "due date",
};

function renderValue(value: unknown): string {
  if (value === null || value === undefined) return "-";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "string" && /^[a-z_]+$/.test(value)) {
    return labelForCode(value);
  }
  return String(value);
}

/** Baseline-versus-scenario movement: milestones first, then the critical
 * path, then per-story changes - the Jira rule is that this view shows
 * milestone and critical-path movement, not just field changes. */
export default function DiffImpact({ diff, criticalPath }: DiffImpactProps) {
  const milestoneIds = Object.keys(diff.milestones).sort();
  const itemKeys = Object.keys(diff.items).sort();
  const movement = criticalPath
    ? criticalPathMovement(criticalPath.baseline, criticalPath.scenario)
    : null;
  const empty =
    milestoneIds.length === 0 &&
    itemKeys.length === 0 &&
    (!movement || (movement.entered.length === 0 && movement.left.length === 0));

  return (
    <div className="diff">
      <section className="diff-section">
        <h4>Milestone movement</h4>
        {milestoneIds.length === 0 ? (
          <p className="diff-none">No milestone moves.</p>
        ) : (
          milestoneIds.map((mid) => (
            <table className="diff-table" key={mid}>
              <caption>{mid}</caption>
              <thead>
                <tr>
                  <th scope="col">field</th>
                  <th scope="col">baseline</th>
                  <th scope="col">scenario</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(diff.milestones[mid]).map(([field, change]) => (
                  <tr key={field}>
                    <th scope="row">{MILESTONE_FIELD_LABELS[field] ?? field}</th>
                    <td>{renderValue(change.baseline)}</td>
                    <td className="diff-after">{renderValue(change.scenario)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ))
        )}
      </section>

      <section className="diff-section">
        <h4>Critical-path movement</h4>
        {movement === null ? (
          <p className="diff-none">
            Not recorded on this proposal (created before critical-path
            membership was stored on impact).
          </p>
        ) : movement.entered.length === 0 && movement.left.length === 0 ? (
          <p className="diff-none">
            The critical path keeps the same stories (
            {criticalPath!.scenario.join(", ") || "none"}).
          </p>
        ) : (
          <ul className="diff-cp">
            {movement.entered.map((key) => (
              <li key={`in-${key}`}>
                <span className="cp-entered">enters critical path</span> {key}
              </li>
            ))}
            {movement.left.map((key) => (
              <li key={`out-${key}`}>
                <span className="cp-left">leaves critical path</span> {key}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="diff-section">
        <h4>Story movement</h4>
        {itemKeys.length === 0 ? (
          <p className="diff-none">
            No story forecasts move - the change is absorbed.
          </p>
        ) : (
          itemKeys.map((key) => {
            const { delta_calendar_days, ...fields } = diff.items[key];
            return (
              <table className="diff-table" key={key}>
                <caption>
                  {key}
                  {typeof delta_calendar_days === "number" && (
                    <span
                      className={`delta ${delta_calendar_days > 0 ? "delta-bad" : "delta-good"}`}
                    >
                      {delta_calendar_days > 0 ? "+" : ""}
                      {delta_calendar_days} calendar day
                      {Math.abs(delta_calendar_days) === 1 ? "" : "s"}
                    </span>
                  )}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">field</th>
                    <th scope="col">baseline</th>
                    <th scope="col">scenario</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(fields).map(([field, change]) => (
                    <tr key={field}>
                      <th scope="row">{ITEM_FIELD_LABELS[field] ?? field}</th>
                      <td>{renderValue(change.baseline)}</td>
                      <td className="diff-after">{renderValue(change.scenario)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            );
          })
        )}
      </section>

      {diff.notes.length > 0 && (
        <section className="diff-section">
          <h4>Engine notes</h4>
          <ul className="diff-notes">
            {diff.notes.map((note, index) => (
              <li key={index}>
                <strong>{note.key}</strong>: {note.detail} (
                {labelForCode(note.code)})
              </li>
            ))}
          </ul>
        </section>
      )}

      {empty && (
        <p className="diff-absorbed">
          Nothing moves under this change set: downstream capacity absorbs it.
        </p>
      )}
    </div>
  );
}
