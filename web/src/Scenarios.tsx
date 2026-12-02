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
  criticalPathMovement,
  describeChangeSet,
  MINUTES_PER_EFFORT_DAY,
  type BuilderRow,
} from "./lib";
import { timelinePercent } from "./boardLib";
import {
  evaluationAssumptions,
  evaluationScale,
  finishText,
  incompleteMilestones,
  milestoneMoves,
  roleAllows,
  roleGateReason,
  storyMoves,
} from "./scenarioLib";
import { soleKey } from "./copilotLib";
import type { TabContext } from "./Workspace";
import type {
  BoardData,
  ChangeKind,
  ChangeSet,
  Evaluation,
  Scenario,
  User,
} from "./types";

interface ScenariosProps {
  board: BoardData | null;
  user: User;
  active: boolean;
  onSessionLost: (reason: string) => void;
  onProposalCreated: (id: string) => void;
  /** RC1-720: report what this tab has on screen (the draft and the single
   * record it targets, if any) for the Copilot's explicit page context. */
  onPageContext?: (context: TabContext | null) => void;
}

/** Guided what-if workflow (RC1-719): define changes → review impact →
 * save or propose. Evaluation is an explicit action - there is no
 * automatic preview - and nothing touches program state until a saved
 * draft or a proposal. Role-disabled actions explain themselves via the
 * mirrored role matrix (scenarioLib); the server checks every request
 * again and its refusals render verbatim. */
export default function Scenarios({
  board,
  user,
  active,
  onSessionLost,
  onProposalCreated,
  onPageContext,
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

  const isPlanner = roleAllows(user.role, "planner");

  // RC1-720: what this tab has on screen, for the Copilot's explicit page
  // context. The entity is the draft's single target record (never a guess
  // between several); keys are reported as typed - the server revalidates
  // them as untrusted.
  useEffect(() => {
    if (!onPageContext) return;
    const keys = [
      ...new Set(rows.map((row) => row.key.trim()).filter(Boolean)),
    ];
    const trimmed = name.trim();
    if (rows.length === 0 && !trimmed) {
      onPageContext(null);
      return;
    }
    onPageContext({
      label: trimmed
        ? `the Scenarios draft "${trimmed}"`
        : `an unsaved Scenarios draft (${rows.length} change${rows.length === 1 ? "" : "s"})`,
      entity: soleKey(keys),
    });
  }, [rows, name, onPageContext]);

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
  const storyTitles = new Map(
    board?.epics.flatMap((epic) =>
      epic.stories.map((story) => [story.key, story.title] as const),
    ) ?? [],
  );
  const milestoneNames = new Map(
    board?.milestones.map((m) => [m.id, m.name ?? m.id] as const) ?? [],
  );

  const updateRow = (index: number, patch: Partial<BuilderRow>) => {
    setRows((prev) =>
      prev.map((row, i) => (i === index ? { ...row, ...patch } : row)),
    );
  };

  const addRow = (kind: ChangeKind) => {
    setRows((prev) => [
      ...prev,
      kind === "finish_delays"
        ? { kind, key: "", delayMode: "working_days" as const }
        : { kind, key: "" },
    ]);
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
      setNotice(`Draft "${name.trim()}" saved. Nothing on the board changed.`);
      refresh();
    });
  };

  const discard = () => {
    setRows([]);
    setRowErrors([]);
    setEvaluation(null);
    setName("");
    setTitle("");
    setError(null);
    setNotice("Discarded. Nothing was saved.");
  };

  const evaluateSaved = (scenario: Scenario) => {
    run(async () => {
      const result = await evaluateScenario(scenario.id);
      setRows(changeSetToRows(scenario.changes));
      setRowErrors([]);
      setName(scenario.name);
      setEvaluation(result);
    });
  };

  const loadIntoBuilder = (scenario: Scenario) => {
    setRows(changeSetToRows(scenario.changes));
    setRowErrors([]);
    setName(scenario.name);
    setEvaluation(null);
    setNotice(`Loaded ${scenario.id} into step 1. Evaluate to review its impact.`);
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

  const evaluationStale =
    evaluation !== null &&
    board !== null &&
    board.state_revision !== evaluation.state_revision;

  const steps = [
    {
      n: 1,
      label: "Define changes",
      detail: `${rows.length} change${rows.length === 1 ? "" : "s"}`,
      state: rows.length > 0 ? "done" : "current",
    },
    {
      n: 2,
      label: "Review impact",
      detail: evaluation
        ? `${Object.keys(evaluation.diff.milestones).length} milestone${Object.keys(evaluation.diff.milestones).length === 1 ? "" : "s"} move`
        : "evaluate first",
      state: evaluation ? "done" : rows.length > 0 ? "current" : "todo",
    },
    {
      n: 3,
      label: "Save or propose",
      detail: "nothing saved before this step",
      state: evaluation ? "current" : "todo",
    },
  ];

  return (
    <div className="scenario-flow">
      <header className="scenario-flow-head">
        <input
          className="scenario-name"
          aria-label="Scenario name"
          placeholder="What if … ? (name this scenario)"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <p className="scenario-flow-status">
          draft scenario
          {evaluation
            ? ` · evaluated at revision ${evaluation.state_revision}`
            : " · not evaluated yet"}
          {" · "}nothing changes the board from this screen
        </p>
      </header>

      <ol className="stepper" aria-label="Workflow steps">
        {steps.map((step) => (
          <li key={step.n} className={`step step-${step.state}`}>
            <span className="step-n">{step.n}</span> <strong>{step.label}</strong>
            <span className="step-detail"> · {step.detail}</span>
          </li>
        ))}
      </ol>

      <section className="flow-section" aria-label="Step 1: define changes">
        <h4 className="section-label">1 · Define changes</h4>
        {rows.length === 0 && (
          <p className="step-placeholder">
            Add a change below. The four change kinds stay distinct: a target
            date move, a finish delay, added effort, and a remaining-effort
            override never convert into one another.
          </p>
        )}
        {rows.map((row, index) => (
          <div className="change-card" key={index}>
            <div className="change-card-head">
              <span className="change-card-kind">
                {index + 1} · {CHANGE_KIND_LABELS[row.kind]}
              </span>
              <button
                className="btn btn-quiet"
                aria-label={`Remove row ${index + 1}`}
                onClick={() =>
                  setRows((prev) => prev.filter((_, i) => i !== index))
                }
              >
                ✕
              </button>
            </div>
            <div className="change-card-body">
              <div className="change-card-key">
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
                  onChange={(event) =>
                    updateRow(index, { key: event.target.value })
                  }
                />
                <span className="change-card-title">
                  {storyTitles.get(row.key.trim()) ??
                    milestoneNames.get(row.key.trim()) ??
                    ""}
                </span>
              </div>
              {row.kind === "finish_delays" && (
                <div
                  className="mode-toggle"
                  role="group"
                  aria-label={`Delay mode for row ${index + 1}`}
                >
                  <button
                    className={`view-toggle-btn${(row.delayMode ?? "working_days") === "working_days" ? " view-toggle-active" : ""}`}
                    aria-pressed={(row.delayMode ?? "working_days") === "working_days"}
                    onClick={() =>
                      updateRow(index, { delayMode: "working_days", date: undefined })
                    }
                  >
                    + working days
                  </button>
                  <button
                    className={`view-toggle-btn${row.delayMode === "not_before" ? " view-toggle-active" : ""}`}
                    aria-pressed={row.delayMode === "not_before"}
                    onClick={() =>
                      updateRow(index, { delayMode: "not_before", days: undefined })
                    }
                  >
                    pick a date
                  </button>
                </div>
              )}
              {row.kind === "target_date_changes" ||
              (row.kind === "finish_delays" && row.delayMode === "not_before") ? (
                <label className="change-card-field">
                  {row.kind === "finish_delays"
                    ? "finish no earlier than"
                    : "new due/target date"}
                  <input
                    type="date"
                    aria-label={`Date for row ${index + 1}`}
                    value={row.date ?? ""}
                    onChange={(event) =>
                      updateRow(index, { date: event.target.value })
                    }
                  />
                </label>
              ) : (
                <label className="change-card-field">
                  {row.kind === "finish_delays"
                    ? "delay by working days"
                    : row.kind === "added_effort_minutes"
                      ? "add effort (days)"
                      : "remaining effort (days)"}
                  <input
                    type="number"
                    aria-label={`Days for row ${index + 1}`}
                    min={
                      row.kind === "remaining_overrides"
                        ? 0
                        : row.kind === "finish_delays"
                          ? 1
                          : undefined
                    }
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
                </label>
              )}
              <p className="change-card-hint">{KIND_HINTS[row.kind]}</p>
            </div>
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
        <div className="add-change" aria-label="Add a change">
          <span className="add-change-label">+ add a change</span>
          <div className="add-change-grid">
            {(Object.entries(CHANGE_KIND_LABELS) as [ChangeKind, string][]).map(
              ([kind, label]) => (
                <button
                  key={kind}
                  className="btn btn-quiet"
                  onClick={() => addRow(kind)}
                >
                  + {label}
                </button>
              ),
            )}
          </div>
        </div>
        <div className="builder-actions">
          <button
            className="btn"
            disabled={busy || rows.length === 0}
            onClick={evaluateBuilder}
          >
            Evaluate
          </button>
          <span className="propose-note">
            Evaluation is explicit - there is no automatic preview. Dates come
            from the scheduling engine, not the AI, and nothing is saved until
            step 3.
          </span>
        </div>
        {rowErrors.length > 0 && (
          <ul className="pane-error" role="alert">
            {rowErrors.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        )}
      </section>

      <section className="flow-section" aria-label="Step 2: review impact">
        <h4 className="section-label">2 · Review impact</h4>
        {!evaluation && (
          <p className="step-placeholder">
            Define changes and press Evaluate to compare the scenario against
            the baseline forecast.
          </p>
        )}
        {evaluation && (
          <ReviewImpact
            evaluation={evaluation}
            stale={evaluationStale}
            boardRevision={board?.state_revision ?? null}
            storyTitles={storyTitles}
            milestoneNames={milestoneNames}
            totalStories={storyKeys.length}
          />
        )}
      </section>

      <section className="flow-section" aria-label="Step 3: save or propose">
        <h4 className="section-label">3 · Save or propose</h4>
        <div className="save-propose">
          <div className="decision-card">
            <h5>Save as a draft</h5>
            <p className="decision-card-note">
              Keeps the scenario for you to come back to. Nothing on the board
              changes.
            </p>
            <div className="decision-card-actions">
              <button
                className="btn"
                disabled={!isPlanner || busy || rows.length === 0}
                onClick={saveScenario}
              >
                Save draft
              </button>
              <button className="btn btn-quiet" disabled={busy} onClick={discard}>
                Discard
              </button>
            </div>
            {!isPlanner && (
              <p className="role-gate">{roleGateReason("planner", user.role)}</p>
            )}
          </div>
          <div className="decision-card">
            <h5>Propose to approvers</h5>
            <p className="decision-card-note">
              An approver reviews it. The board changes only when they approve
              and apply
              {evaluation
                ? `; the proposal binds to revision ${evaluation.state_revision}, the one it was evaluated at`
                : ""}
              .
            </p>
            <input
              aria-label="Proposal title"
              placeholder="proposal title"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
            <div className="decision-card-actions">
              <button
                className="btn"
                disabled={!isPlanner || busy || !evaluation}
                onClick={propose}
              >
                Propose
              </button>
            </div>
            {evaluation === null && (
              <p className="decision-card-note">
                Evaluate first: a proposal records the impact and the revision
                it was computed against.
              </p>
            )}
            {!isPlanner && (
              <p className="role-gate">{roleGateReason("planner", user.role)}</p>
            )}
          </div>
        </div>
        <p className="propose-note">
          Any role can evaluate. Saving and proposing need the planner role;
          applying stays an approver action on the Proposals tab. The server
          enforces every rule again on each request, whatever is enabled here.
        </p>
      </section>

      {error && (
        <p className="pane-error" role="alert">
          {error}
        </p>
      )}
      {notice && <p className="pane-notice">{notice}</p>}

      <section className="flow-section" aria-label="Saved drafts">
        <h4 className="section-label">Saved drafts</h4>
        {scenarios === null && <p>Loading…</p>}
        {scenarios !== null && scenarios.length === 0 && (
          <p className="diff-none">
            None yet. Build a change set above and save it as a draft.
          </p>
        )}
        <div className="scenario-cards">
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
                  Load into step 1
                </button>
                <button
                  className="btn btn-quiet"
                  disabled={busy || !isPlanner}
                  title={
                    isPlanner ? undefined : roleGateReason("planner", user.role)
                  }
                  onClick={() => removeScenario(scenario)}
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

const KIND_HINTS: Record<ChangeKind, string> = {
  target_date_changes:
    "Moves the due/target date only. The forecast itself does not change; what changes is how it compares to the date.",
  finish_delays:
    "The engine schedules Mon-Fri working days; holidays are not modeled. A delay pushes downstream work and adds no effort.",
  added_effort_minutes:
    "Adds work on top of the story's estimate, using the assignee's capacity.",
  remaining_overrides:
    "Overrides the remaining effort the engine would otherwise assume for the story.",
};

/** Step 2 content: assumptions above impact, then milestone movement, the
 * dependency-only critical path, before/after story timelines, and the
 * exact field changes. Everything renders existing engine output. */
function ReviewImpact({
  evaluation,
  stale,
  boardRevision,
  storyTitles,
  milestoneNames,
  totalStories,
}: {
  evaluation: Evaluation;
  stale: boolean;
  boardRevision: number | null;
  storyTitles: Map<string, string>;
  milestoneNames: Map<string, string>;
  totalStories: number;
}) {
  const assumptions = evaluationAssumptions(evaluation.scenario);
  const incomplete = incompleteMilestones(evaluation.scenario);
  const milestones = milestoneMoves(evaluation);
  const stories = storyMoves(evaluation);
  const scale = evaluationScale(evaluation);
  const movement = criticalPathMovement(
    evaluation.baseline.critical_path.critical_keys,
    evaluation.scenario.critical_path.critical_keys,
  );
  const leftSet = new Set(movement.left);
  const enteredSet = new Set(movement.entered);
  const unmoved = totalStories - stories.length;

  return (
    <div className="review-impact">
      <p className="chip chip-quiet">
        evaluated as of {evaluation.as_of_date} at revision{" "}
        {evaluation.state_revision} - reproducible: same revision + same
        changes = same diff
      </p>
      {stale && (
        <p className="warning" role="alert">
          The program has changed since this evaluation (revision{" "}
          {evaluation.state_revision} -&gt; {boardRevision}). Re-evaluate
          before proposing, or the proposal will be flagged stale.
        </p>
      )}
      <ul className="change-lines">
        {describeChangeSet(evaluation.changes).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>

      <div className="assumptions-box">
        <h5>Assumptions behind these dates</h5>
        <ul>
          {assumptions.length === 0 && (
            <li>The engine recorded no assumptions for this run.</li>
          )}
          {assumptions.map((line) => (
            <li key={line.code}>
              {line.label}
              {line.keys.length > 0 && (
                <span className="assumption-keys"> — {line.keys.join(", ")}</span>
              )}
            </li>
          ))}
          {incomplete.length > 0 && (
            <li className="assumption-caveat">
              {incomplete.join(", ")}: forecast incomplete — dates shown are
              lower bounds from known work only, not finish dates.
            </li>
          )}
          {evaluation.diff.notes.map((note, index) => (
            <li className="assumption-caveat" key={`note-${index}`}>
              Side effect — {note.key}: {note.detail}
            </li>
          ))}
        </ul>
      </div>

      <h5 className="review-h">Milestones</h5>
      <div className="ms-moves">
        {milestones.map((row) => (
          <div className="ms-move-row" key={row.id}>
            <span className="ms-move-name">
              {milestoneNames.get(row.id) ?? row.id}
            </span>
            {row.moved ? (
              <span className={`ms-move${row.lateAfter ? " ms-move-late" : ""}`}>
                {finishText(row.before)} → <strong>{finishText(row.after)}</strong>
              </span>
            ) : (
              <span className="ms-move ms-move-none">no change</span>
            )}
            <span className="ms-move-target">
              {row.target ? `target ${row.target}` : "no target"}
              {row.after.lowerBound && " · lower bound only"}
            </span>
          </div>
        ))}
      </div>

      <h5 className="review-h">Dependency-only critical path</h5>
      <p className="board-note">
        Zero slack on dependencies only - separate from the
        capacity-constrained forecast the bars below show.
      </p>
      {movement.entered.length === 0 && movement.left.length === 0 ? (
        <p className="diff-none">
          The critical path keeps the same stories (
          {evaluation.scenario.critical_path.critical_keys.join(", ") || "none"}
          ).
        </p>
      ) : (
        <div className="cp-compare">
          <div className="cp-line">
            <span className="cp-line-label">before</span>
            {evaluation.baseline.critical_path.critical_keys.map((key) => (
              <span
                key={key}
                className={`cp-chip${leftSet.has(key) ? " cp-chip-leaves" : ""}`}
              >
                {key}
                {leftSet.has(key) && " leaves"}
              </span>
            ))}
          </div>
          <div className="cp-line">
            <span className="cp-line-label">after</span>
            {evaluation.scenario.critical_path.critical_keys.map((key) => (
              <span
                key={key}
                className={`cp-chip${enteredSet.has(key) ? " cp-chip-enters" : ""}`}
              >
                {key}
                {enteredSet.has(key) && " enters"}
              </span>
            ))}
          </div>
        </div>
      )}

      <h5 className="review-h">Stories that move · {stories.length}</h5>
      {stories.length === 0 ? (
        <p className="diff-absorbed">
          Nothing moves under this change set: downstream capacity absorbs it.
        </p>
      ) : (
        <div className="eval-timeline">
          {scale && (
            <div className="timeline-axis" aria-hidden="true">
              {scale.ticks.map((tick) => (
                <span
                  key={tick.label + tick.percent}
                  className="timeline-month"
                  style={{ left: `${tick.percent}%` }}
                >
                  {tick.label}
                </span>
              ))}
            </div>
          )}
          {stories.map((row) => (
            <div className="timeline-row" key={row.key}>
              <div className="timeline-label">
                <span className="story-key">{row.key}</span>{" "}
                {storyTitles.get(row.key) ?? ""}
              </div>
              <div className="timeline-track">
                {scale && row.baseline.start && row.baseline.finish ? (
                  <span
                    className="timeline-bar timeline-bar-before"
                    style={{
                      left: `${timelinePercent(scale, row.baseline.start)}%`,
                      width: `${Math.max(
                        1,
                        timelinePercent(scale, row.baseline.finish) -
                          timelinePercent(scale, row.baseline.start),
                      )}%`,
                    }}
                    title={`before: ${row.baseline.start} → ${row.baseline.finish}`}
                  />
                ) : (
                  <span className="timeline-nobar">before: no forecast</span>
                )}
                {scale && row.scenario.start && row.scenario.finish ? (
                  <span
                    className={`timeline-bar timeline-bar-after${row.onCriticalPathAfter ? " timeline-bar-critical" : ""}`}
                    style={{
                      left: `${timelinePercent(scale, row.scenario.start)}%`,
                      width: `${Math.max(
                        1,
                        timelinePercent(scale, row.scenario.finish) -
                          timelinePercent(scale, row.scenario.start),
                      )}%`,
                    }}
                    title={`after: ${row.scenario.start} → ${row.scenario.finish}`}
                  />
                ) : (
                  <span className="timeline-nobar">after: no forecast</span>
                )}
              </div>
              <span
                className={`timeline-delta${(row.deltaCalendarDays ?? 0) > 0 ? " delta-bad" : ""}`}
              >
                {row.deltaCalendarDays === null
                  ? ""
                  : `${row.deltaCalendarDays > 0 ? "+" : ""}${row.deltaCalendarDays}d`}
              </span>
            </div>
          ))}
          <p className="timeline-legend">
            <span className="legend-swatch legend-before" /> before ·{" "}
            <span className="legend-swatch legend-critical" /> after, on the
            dependency-only critical path ·{" "}
            <span className="legend-swatch legend-forecast" /> after · deltas
            are calendar days between the two forecasts
          </p>
          {unmoved > 0 && (
            <p className="board-note">
              {unmoved} more stor{unmoved === 1 ? "y does" : "ies do"} not move
              under this change set.
            </p>
          )}
        </div>
      )}

      <details className="exact-changes">
        <summary>Exact field changes (baseline vs scenario)</summary>
        <DiffImpact
          diff={evaluation.diff}
          criticalPath={{
            baseline: evaluation.baseline.critical_path.critical_keys,
            scenario: evaluation.scenario.critical_path.critical_keys,
          }}
        />
      </details>
    </div>
  );
}

/** Inverse of buildChangeSet for "load into step 1": engine minutes come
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
