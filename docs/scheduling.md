# Scheduling conventions (RC1-706)

The scheduling engine (`src/scheduler.py`) is pure Python: no I/O, no LLM,
no Cloudflare imports. Same inputs always produce the same output. The
adapter (`src/schedule_adapter.py`) converts the RC1-705 store into engine
inputs. This page records the conventions both implement and the assumptions
behind them.

## Calendar and capacity

- Date-only values with an explicit `as_of_date`; the working week is
  Monday-Friday. Holidays and individual leave calendars are deferred.
- One effort-day equals **480 minutes**. All effort is stored and computed
  as integer minutes; nobody is assumed to have eight hours available per
  weekday - availability comes only from the capacity calendar.
- Each member's sprint capacity is distributed evenly across that sprint's
  weekdays. The integer remainder is assigned one minute at a time to the
  **earliest weekdays** (the stable, documented order).
- `as_of_date` means the beginning of that date: its own capacity is still
  available; strictly past dates supply none. Mid-sprint forecasts therefore
  use only the capacity on remaining dates, never the full sprint budget
  compressed into them.
- Forecast finish is the last working date used. Finish-to-start successors
  become eligible the **next working day**; same-day handoffs are out of
  scope.
- The forecast stops at the supplied capacity calendar's end (the horizon).
  No future capacity is invented; work that overflows is reported as
  overcommitment (`capacity_calendar_exhausted`), not given a date.

## Total and remaining effort

- Total estimated effort (`estimate_minutes`) and remaining effort
  (`remaining_minutes`) are distinct; forecasts use remaining effort.
- **Backlog:** missing remaining effort defaults to the total estimate, and
  the result records the assumption (`remaining_defaulted_to_estimate`).
- **In progress / in review:** a complete forecast requires explicit
  remaining effort. Completion is never inferred from elapsed time or a
  fixed percentage; without an explicit value the forecast is `incomplete`
  with reason `missing_remaining_effort`.
- **Blocked:** remaining effort is retained; blocker resolution is evaluated
  separately. A known (in-graph) dependency yields eligibility when it
  finishes; an external blocker with no known resolution makes the forecast
  incomplete (`unknown_blocker_resolution`).
- **Done:** zero remaining effort; the actual completion date is preserved.
- A changed total estimate never silently overwrites explicit remaining
  effort: explicit values (including `remaining_overrides` through the
  adapter) are authoritative, and the estimate feeds only the backlog
  default.

### Day -> minute conversion from RC1-705

RC1-705's fixtures and schema store effort in days (`estimate_days`,
`capacity_days`). Rather than regenerate them, the adapter performs one
explicit conversion: `minutes = round(days * 480)`, always an int (Workers
RPC turns `3.0` into `3`; see ADR-001). The fixtures and their golden digest
are unchanged.

### Owner-reported remaining effort

The convention forbids inferring remaining effort from elapsed time, and the
RC1-705 program fixture carries none - so explicit values arrive the way
they would in a real program: the owners report them. A second deterministic
fixture (`src/remaining_fixtures.py`, hand-chosen constants with its own
golden digest) supplies owner reports for eight of the nine active stories.
They are seeded into the `remaining_reports` table (story, minutes,
reported_by, reported_on) and merged by the adapter as explicit remaining
effort with provenance `owner_report`; the `remaining_overrides` argument
still outranks them, and every work item and result carries its
`remaining_source` (`override` / `owner_report` / `done` /
`estimate_default` / unknown).

**PC-32** (the unestimated in-progress story) is deliberately left
unreported so uncertainty handling and C9 risk surfacing stay demonstrable
on stock data. **PC-16** (the stale story) was reported once, when it
started, and has had no activity since: it forecasts, and still surfaces as
stale. Sprint carryover (`sprint_changed` events at each sprint close) is
bookkeeping, not activity, so it does not reset the stale clock.

The stock board shows three distinct milestone states (RC1-734): Telemetry
GA **on track**, Compliance Audit **late** (its known work lands six days
after the target), and March Launch **unknown** - its only gaps are PC-4's
deliberate data-quality seeds (PC-32 unreported; PC-33 unassigned and
unestimated; PC-36 unestimated), and the upstream forecasts they leave
incomplete. Dev's other forecasts carry `unknown_competing_work`. The sprint
calendar runs past every milestone target, so no forecast ends on
`capacity_calendar_exhausted`.

With the reports, Marcus is unknown-free and the PRD's flagship what-if
("if PC-23 slips a week, what moves?") forecasts end to end: a five-day slip
is absorbed by his other started work (the diff shows nothing downstream
moves, and why), while a ten-day slip pushes PC-24. Applied proposals
(RC1-707) update `remaining_reports`, with each change appended to the
history log for audit.

### Owner-reported finish constraints

Applied proposals can also persist a reported finish delay: the
`finish_constraints` table (story, not_before, reported_by, reported_on) is
the stored form of the engine's `finish_not_before` input, and the adapter
merges it into every forecast. An empty table reproduces the pre-RC1-707
behavior exactly.

## Resource-constrained forecast

- One finite capacity budget per assignee; different assignees proceed
  concurrently.
- Each working day, eligible work (dependencies satisfied, no external
  blocker, known remaining effort) is allocated each person's capacity in
  this order: **already-started work first** (started in reality, or earlier
  in the simulated schedule), then explicit priority (`P0` highest; missing
  priority sorts after `P3`), then stable ticket-key order.
- Started, non-blocked work is treated as factually underway even when a
  recorded blocker is unfinished; the result records the
  `started_overrides_dependencies` assumption.
- This is a reproducible heuristic, not a claim of optimal resource
  scheduling.
- Overcommitment is reported separately from completion dates: overflow work
  lists its remaining minutes at the horizon, and completing it requires
  future capacity.

## Date changes and scenarios

`scheduler.apply_scenario` keeps the change kinds distinct, so the
scenario store (RC1-707), chat (RC1-708), and review UI (RC1-710) can
preserve the distinction:

| Change | Input | Effect |
|---|---|---|
| Target change | `target_date_changes` | Due-date/target comparisons move (overdue, slip); effort and downstream scheduling do not |
| Reported finish delay | `finish_delays` | A finish-not-before constraint relative to the **baseline forecast**; delays downstream eligibility without inventing effort or consuming capacity |
| Additional work | `added_effort_minutes` | Increases remaining effort and consumes capacity |
| Remaining override | `remaining_overrides` | Hypothetical explicit remaining effort, scenario-side only (provenance `override`); applied before added effort, ignored for done work |

Ambiguous wording ("push it out a week") is clarified by the chat layer,
never guessed by the engine. The result carries baseline, scenario, and a
field-level diff. Scenarios persist these change sets as named overlays, and
proposals bind them - resolved to absolute old -> new mutations - to the
exact state revision their impact was computed against (see
`docs/adr/002-change-control.md`).

## Input bounds (RC1-730)

Validated before any loop or allocation, on chat and direct
what-if/scenario/proposal paths alike; violations are controlled 400s:

- **Dates** (`as_of`, target dates, `not_before`): `2000-01-01` through
  `2100-12-31` (`change_control.DATE_MIN`/`DATE_MAX`; values are
  normalized to `YYYY-MM-DD`).
- **Effort**: at most 1,300 working days (`MAX_WORKING_DAYS`, five
  260-working-day years) for `finish_delays[...].working_days`, and
  624,000 minutes (`MAX_EFFORT_MINUTES`) for `added_effort_minutes` and
  `remaining_overrides`.
- **Scheduling span**: the simulation walks the calendar day by day from
  `as_of` to the capacity horizon, so `scheduler.schedule_program` raises
  `SchedulingSpanError` (mapped to 400) when that span exceeds
  `MAX_SCHEDULING_SPAN_DAYS` (3,660 days) rather than iterating it. An
  `as_of` *after* the horizon simply yields no simulated capacity, as
  before.

The seeded program and every documented demo sit well inside these bounds.

## Unknowns and forecast quality

- Missing estimates are never silently treated as zero. Results carry
  structured reason codes: `missing_remaining_effort`,
  `unknown_blocker_resolution`, `missing_assignee_capacity`,
  `capacity_calendar_exhausted`, `dependency_cycle`,
  `upstream_forecast_incomplete`.
- Uncertainty propagates: dependents of unforecastable work are
  `incomplete`; dependents of assumption-based work are at best
  `assumption_dependent`; forecasts for people who also hold
  unknown-remaining work are flagged `unknown_competing_work`.
- A milestone with unknown required work returns an **incomplete** forecast.
  The known-work date is exposed only as `known_work_finish` with
  `known_work_is_lower_bound: true` - never as the full completion forecast.
- Forecast quality is evidence completeness - `complete`,
  `assumption_dependent`, or `incomplete` with reasons - not an unsupported
  probability.

## Dependency-only critical path and slack

Calculated and labeled separately from the resource-constrained forecast.
Durations assume one dedicated 480-minute effort-day per working day
(`ceil(remaining / 480)`), ignoring shared capacity, sprint boundaries, and
external blockers - recorded in the result as the
`dependency_only_full_day_duration` assumption. Dependency slack is **not**
a guarantee that a slip is harmless under shared capacity; the
resource-constrained forecast is the arbiter of dates.

## Worked example

Two people; `as_of_date` Monday 2026-12-07. Ana has 480 minutes/day, Ben
240 minutes/day (half-time), Monday-Friday. Milestone M targets Thursday
2026-12-10 and gates all four stories.

| Story | Assignee | Status | Estimate | Remaining | Depends on |
|---|---|---|---|---|---|
| T-1 | ana | in_progress | 960 | 480 (explicit) | - |
| T-2 | ana | backlog | 960 | defaulted to 960 | T-1 |
| T-3 | ben | backlog | 480 | defaulted to 480 | - |
| T-4 | ben | backlog | 480 | defaulted to 480 | T-2 |

Resource-constrained forecast:

- **T-1** uses Ana's Monday: finishes Mon 12-07, `complete` (explicit
  remaining).
- **T-2** becomes eligible Tuesday (next working day after its blocker),
  needs two of Ana's days: finishes Wed 12-09, `assumption_dependent`
  (`remaining_defaulted_to_estimate`).
- **T-3** needs 480 minutes at Ben's 240/day: Mon + Tue, finishes Tue 12-08.
- **T-4** becomes eligible Thursday, needs two of Ben's half-days: finishes
  Fri 12-11.
- **Milestone M**: projected Fri 12-11 vs target Thu 12-10 -> `slip_days: 1`,
  `assumption_dependent` (it inherits the backlog defaults).

Dependency-only view (full-day durations: T-1 = 1d, T-2 = 2d, T-3 = 1d,
T-4 = 1d): critical path T-1 -> T-2 -> T-4 (slack 0), T-3 has 3 days of
dependency slack. Note the divergence from the capacity view - T-4's
dependency-only earliest finish is Thu, but Ben's half-time capacity makes
the real forecast Friday. That is exactly why dependency slack is never
quoted as schedule safety.

This example is executable: `tests/test_scheduling_docs.py` runs it and
asserts every number above.
