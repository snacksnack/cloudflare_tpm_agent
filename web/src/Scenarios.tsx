import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  createProposal,
  createScenario,
  deleteScenario,
  evaluateScenario,
  evaluateWhatIf,
  listScenarios,
} from "./api";
import DiffImpact from "./DiffImpact";
import {
  buildChangeSet,
  CHANGE_KIND_LABELS,
  describeChangeSet,
  MINUTES_PER_EFFORT_DAY,
  type BuilderRow,
} from "./lib";
import type {
  BoardData,
  ChangeKind,
  ChangeSet,
  Evaluation,
  Scenario,
} from "./types";

interface ScenariosProps {
  board: BoardData | null;
  active: boolean;
  onSessionLost: (reason: string) => void;
  onProposalCreated: (id: string) => void;
}

/** Scenario builder and baseline-versus-scenario comparison (RC1-710).
 * Scenarios are exploratory drafts; nothing here touches program state.
 * Turning an evaluated change set into a change goes through a proposal,
 * which the server gates (planner to create, approver to apply). */
export default function Scenarios({
  board,
  active,
  onSessionLost,
  onProposalCreated,
}: ScenariosProps) {
  const [scenarios, setScenarios] = useState<Scenario[] | null>(null);
  const [rows, setRows] = useState<BuilderRow[]>([]);
  const [rowErrors, setRowErrors] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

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

  const refresh = useCallback(() => {
    listScenarios().then(setScenarios).catch(fail);
  }, [fail]);

  useEffect(() => {
    if (active) refresh();
  }, [active, refresh]);

  const storyKeys =
    board?.epics.flatMap((epic) => epic.stories.map((story) => story.key)) ?? [];
  const milestoneIds = board?.milestones.map((m) => m.id) ?? [];

  const updateRow = (index: number, patch: Partial<BuilderRow>) => {
    setRows((prev) =>
      prev.map((row, i) => (i === index ? { ...row, ...patch } : row)),
    );
  };

  const validated = (): ChangeSet | null => {
    const { changes, errors } = buildChangeSet(rows);
    setRowErrors(
      errors.length === 0 && rows.length === 0
        ? ["add at least one change"]
        : errors,
    );
    return changes;
  };

  const run = (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    work()
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const evaluateBuilder = () => {
    const changes = validated();
    if (!changes) return;
    run(async () => {
      const result = await evaluateWhatIf(changes);
      setEvaluation(result);
    });
  };

  const saveScenario = () => {
    const changes = validated();
    if (!changes) return;
    if (!name.trim()) {
      setError("Scenario name required.");
      return;
    }
    run(async () => {
      await createScenario(name.trim(), changes);
      setName("");
      setNotice("Scenario saved.");
      refresh();
    });
  };

  const evaluateSaved = (scenario: Scenario) => {
    run(async () => {
      const result = await evaluateScenario(scenario.id);
      setEvaluation(result);
    });
  };

  const loadIntoBuilder = (scenario: Scenario) => {
    setRows(changeSetToRows(scenario.changes));
    setRowErrors([]);
    setNotice(`Loaded ${scenario.id} into the builder.`);
  };

  const removeScenario = (scenario: Scenario) => {
    run(async () => {
      await deleteScenario(scenario.id);
      refresh();
    });
  };

  const propose = () => {
    if (!evaluation) return;
    if (!title.trim()) {
      setError("Proposal title required.");
      return;
    }
    run(async () => {
      const proposal = await createProposal(
        evaluation.scenario_id
          ? { title: title.trim(), scenario_id: evaluation.scenario_id }
          : { title: title.trim(), changes: evaluation.changes },
      );
      setTitle("");
      onProposalCreated(proposal.id);
    });
  };

  return (
    <div className="scenarios">
      <section className="scenario-list" aria-label="Saved scenarios">
        <h3>Saved scenarios</h3>
        {scenarios === null && <p>Loading…</p>}
        {scenarios !== null && scenarios.length === 0 && (
          <p className="diff-none">
            None yet. Build a change set and save it as a scenario.
          </p>
        )}
        {scenarios?.map((scenario) => (
          <div className="scenario-card" key={scenario.id}>
            <div className="scenario-head">
              <strong>{scenario.id}</strong> {scenario.name}
              <span className="scenario-meta">
                by {scenario.created_by} · {scenario.created_at}
              </span>
            </div>
            <ul className="change-lines">
              {describeChangeSet(scenario.changes).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            <div className="scenario-actions">
              <button
                className="btn btn-quiet"
                disabled={busy}
                onClick={() => evaluateSaved(scenario)}
              >
                Evaluate
              </button>
              <button
                className="btn btn-quiet"
                disabled={busy}
                onClick={() => loadIntoBuilder(scenario)}
              >
                Load into builder
              </button>
              <button
                className="btn btn-quiet"
                disabled={busy}
                onClick={() => removeScenario(scenario)}
              >
                Delete
              </button>
            </div>
          </div>
        ))}
      </section>

      <section className="builder" aria-label="Scenario builder">
        <h3>Scenario builder</h3>
        <p className="builder-note">
          Adjust due or target dates, report finish delays, add effort, or
          override remaining effort, then compare the scenario against the
          baseline forecast. Evaluations never change program data.
        </p>
        {rows.map((row, index) => (
          <div className="builder-row" key={index}>
            <select
              aria-label={`Change kind for row ${index + 1}`}
              value={row.kind}
              onChange={(event) =>
                updateRow(index, {
                  kind: event.target.value as ChangeKind,
                  date: undefined,
                  days: undefined,
                  delayMode: undefined,
                })
              }
            >
              {Object.entries(CHANGE_KIND_LABELS).map(([kind, label]) => (
                <option key={kind} value={kind}>
                  {label}
                </option>
              ))}
            </select>
            <input
              aria-label={`Target for row ${index + 1}`}
              list={
                row.kind === "target_date_changes"
                  ? "keys-stories-milestones"
                  : "keys-stories"
              }
              placeholder={
                row.kind === "target_date_changes"
                  ? "story or milestone"
                  : "story key"
              }
              value={row.key}
              onChange={(event) => updateRow(index, { key: event.target.value })}
            />
            {row.kind === "finish_delays" && (
              <select
                aria-label={`Delay mode for row ${index + 1}`}
                value={row.delayMode ?? "working_days"}
                onChange={(event) =>
                  updateRow(index, {
                    delayMode: event.target.value as BuilderRow["delayMode"],
                  })
                }
              >
                <option value="working_days">by working days</option>
                <option value="not_before">not before a date</option>
              </select>
            )}
            {row.kind === "target_date_changes" ||
            (row.kind === "finish_delays" && row.delayMode === "not_before") ? (
              <input
                type="date"
                aria-label={`Date for row ${index + 1}`}
                value={row.date ?? ""}
                onChange={(event) => updateRow(index, { date: event.target.value })}
              />
            ) : (
              <input
                type="number"
                aria-label={`Days for row ${index + 1}`}
                min={row.kind === "remaining_overrides" ? 0 : row.kind === "finish_delays" ? 1 : undefined}
                step={row.kind === "finish_delays" ? 1 : 0.5}
                placeholder="days"
                value={row.days ?? ""}
                onChange={(event) =>
                  updateRow(index, {
                    days:
                      event.target.value === ""
                        ? undefined
                        : Number(event.target.value),
                  })
                }
              />
            )}
            <button
              className="btn btn-quiet"
              aria-label={`Remove row ${index + 1}`}
              onClick={() => setRows((prev) => prev.filter((_, i) => i !== index))}
            >
              ✕
            </button>
          </div>
        ))}
        <datalist id="keys-stories">
          {storyKeys.map((key) => (
            <option key={key} value={key} />
          ))}
        </datalist>
        <datalist id="keys-stories-milestones">
          {[...storyKeys, ...milestoneIds].map((key) => (
            <option key={key} value={key} />
          ))}
        </datalist>
        <div className="builder-actions">
          <button
            className="btn btn-quiet"
            onClick={() =>
              setRows((prev) => [
                ...prev,
                { kind: "target_date_changes", key: "" },
              ])
            }
          >
            + Add change
          </button>
          <button
            className="btn"
            disabled={busy || rows.length === 0}
            onClick={evaluateBuilder}
          >
            Evaluate what-if
          </button>
          <input
            aria-label="Scenario name"
            placeholder="scenario name"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <button
            className="btn btn-quiet"
            disabled={busy || rows.length === 0}
            onClick={saveScenario}
          >
            Save as scenario
          </button>
        </div>
        {rowErrors.length > 0 && (
          <ul className="pane-error" role="alert">
            {rowErrors.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        )}
        {error && (
          <p className="pane-error" role="alert">
            {error}
          </p>
        )}
        {notice && <p className="pane-notice">{notice}</p>}

        {evaluation && (
          <section className="evaluation" aria-label="Evaluation">
            <h3>
              Baseline vs scenario
              {evaluation.scenario_id && ` (${evaluation.scenario_id})`}
            </h3>
            <p className="chip chip-quiet">
              evaluated as of {evaluation.as_of_date} at revision{" "}
              {evaluation.state_revision} - reproducible: same revision + same
              changes = same diff
            </p>
            <ul className="change-lines">
              {describeChangeSet(evaluation.changes).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            <DiffImpact
              diff={evaluation.diff}
              criticalPath={{
                baseline: evaluation.baseline.critical_path.critical_keys,
                scenario: evaluation.scenario.critical_path.critical_keys,
              }}
            />
            <div className="propose">
              <input
                aria-label="Proposal title"
                placeholder="proposal title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
              />
              <button className="btn" disabled={busy} onClick={propose}>
                Propose this change set
              </button>
              <span className="propose-note">
                Creates a reviewed proposal bound to revision{" "}
                {evaluation.state_revision}; an approver applies or rejects it.
                The server enforces the planner role.
              </span>
            </div>
          </section>
        )}
      </section>
    </div>
  );
}

/** Inverse of buildChangeSet for "load into builder": engine minutes come
 * back as days. */
function changeSetToRows(changes: ChangeSet): BuilderRow[] {
  const rows: BuilderRow[] = [];
  for (const [key, date] of Object.entries(changes.target_date_changes ?? {})) {
    rows.push({ kind: "target_date_changes", key, date });
  }
  for (const [key, spec] of Object.entries(changes.finish_delays ?? {})) {
    rows.push(
      spec.not_before !== undefined
        ? { kind: "finish_delays", key, delayMode: "not_before", date: spec.not_before }
        : { kind: "finish_delays", key, delayMode: "working_days", days: spec.working_days },
    );
  }
  for (const [key, minutes] of Object.entries(changes.added_effort_minutes ?? {})) {
    rows.push({ kind: "added_effort_minutes", key, days: minutes / MINUTES_PER_EFFORT_DAY });
  }
  for (const [key, minutes] of Object.entries(changes.remaining_overrides ?? {})) {
    rows.push({ kind: "remaining_overrides", key, days: minutes / MINUTES_PER_EFFORT_DAY });
  }
  return rows;
}
