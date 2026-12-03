"""Deterministic scheduling engine (RC1-706).

Pure Python, no I/O, no LLM, no Cloudflare/Workers imports: dependency
traversal with cycle detection, a resource-constrained day-by-day forecast,
dependency-only critical path and slack, and milestone forecasts (PRD C3,
C5, C8, C10). Same inputs always produce the same output; inputs are never
mutated. The conventions implemented here, and a worked example, live in
docs/scheduling.md.

The engine works in integer minutes (one effort-day = 480 minutes) and
date-only values. It knows nothing about the Durable Object store or the
day-based RC1-705 fixtures; src/schedule_adapter.py converts those into the
input shape below.

Input shape (plain dicts, Workers-RPC-safe):

    {
      "as_of_date": "2026-12-01",
      "work_items": [
        {
          "key": "PC-23",
          "assignee": "marcus" | None,
          "status": "backlog" | "in_progress" | "blocked" | "in_review" | "done",
          "estimate_minutes": int | None,     # total estimated effort
          "remaining_minutes": int | None,    # None = unknown, never assumed 0
          "remaining_is_assumed": bool,       # True when defaulted from estimate
          "remaining_source": str | None,     # provenance, echoed to results
          "external_blocker": bool,           # blocked with no known resolution
          "started": bool,
          "priority": "P0".."P3" | None,
          "due_date": iso | None,             # target only, never an input to math
          "completed_date": iso | None,       # done stories keep their actual date
          "finish_not_before": iso | None,    # scenario constraint (finish delay)
        }, ...
      ],
      "dependencies": [{"blocker": key, "blocked": key}, ...],  # finish-to-start
      "capacity": [{"assignee": id, "date": iso, "minutes": int}, ...],
      "milestones": [{"id": id, "target_date": iso, "story_keys": [...]}, ...],
    }

Evidence completeness is "complete", "assumption_dependent", or
"incomplete", with machine-readable reason and assumption codes - never an
unsupported probability.
"""

from __future__ import annotations

from datetime import date, timedelta

MINUTES_PER_EFFORT_DAY = 480

# Maximum calendar span the simulation will walk, from as_of_date to the
# capacity horizon (RC1-730): the main loop iterates day by day, so an
# as_of far in the past would turn one request into tens of thousands of
# iterations. Ten years comfortably covers every documented demo and any
# plausible program window.
MAX_SCHEDULING_SPAN_DAYS = 3660


class SchedulingSpanError(ValueError):
    """as_of_date and the capacity horizon are further apart than
    MAX_SCHEDULING_SPAN_DAYS. Callers map this onto a 400."""

PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
UNRANKED_PRIORITY = len(PRIORITY_RANK)  # missing priority sorts after P3

COMPLETE = "complete"
ASSUMPTION_DEPENDENT = "assumption_dependent"
INCOMPLETE = "incomplete"
_LEVEL = {COMPLETE: 0, ASSUMPTION_DEPENDENT: 1, INCOMPLETE: 2}
_BY_LEVEL = [COMPLETE, ASSUMPTION_DEPENDENT, INCOMPLETE]

# Reason codes (evidence-completeness reasons).
R_DEPENDENCY_CYCLE = "dependency_cycle"
R_MISSING_REMAINING = "missing_remaining_effort"
R_UNKNOWN_BLOCKER = "unknown_blocker_resolution"
R_MISSING_CAPACITY = "missing_assignee_capacity"
R_CALENDAR_EXHAUSTED = "capacity_calendar_exhausted"
R_UPSTREAM_INCOMPLETE = "upstream_forecast_incomplete"

# Assumption codes (recorded assumptions behind a produced date).
A_REMAINING_DEFAULTED = "remaining_defaulted_to_estimate"
A_UNKNOWN_COMPETING = "unknown_competing_work"
A_UPSTREAM_ASSUMPTION = "upstream_assumption"
A_STARTED_OVERRIDES_DEPS = "started_overrides_dependencies"
A_DEPENDENCY_ONLY_DURATION = "dependency_only_full_day_duration"


# ---------------------------------------------------------------------------
# Working-day calendar helpers
# ---------------------------------------------------------------------------


def _d(iso):
    return date.fromisoformat(iso)


def is_working_day(day):
    """Monday-Friday. Holidays and individual leave are out of scope."""
    return day.weekday() < 5


def next_working_day(day):
    day = day + timedelta(days=1)
    while not is_working_day(day):
        day = day + timedelta(days=1)
    return day


def roll_to_working_day(day):
    """The given day if it is a working day, else the next working day."""
    while not is_working_day(day):
        day = day + timedelta(days=1)
    return day


def add_working_days(day, n):
    """Advance n working days from `day` (which counts as day zero)."""
    day = roll_to_working_day(day)
    for _ in range(n):
        day = next_working_day(day)
    return day


# ---------------------------------------------------------------------------
# Cycle detection
# ---------------------------------------------------------------------------


def find_cycle_keys(keys, edges):
    """Keys that sit on at least one dependency cycle.

    Peel nodes with no remaining predecessors, then nodes with no remaining
    successors; whatever survives both passes lies on a cycle.
    """
    remaining = set(keys)
    edge_set = {(b, t) for b, t in edges if b in remaining and t in remaining}

    changed = True
    while changed:
        changed = False
        preds = {k: 0 for k in remaining}
        succs = {k: 0 for k in remaining}
        for b, t in edge_set:
            preds[t] += 1
            succs[b] += 1
        removable = {k for k in remaining if preds[k] == 0 or succs[k] == 0}
        if removable:
            changed = True
            remaining -= removable
            edge_set = {
                (b, t) for b, t in edge_set if b in remaining and t in remaining
            }
    return sorted(remaining)


def _topological_order(keys, blockers_of):
    """Deterministic topological order (cycle members excluded by caller):
    Kahn's algorithm with a sorted ready list."""
    keys = sorted(keys)
    pending = {k: {b for b in blockers_of.get(k, []) if b in keys} for k in keys}
    order = []
    ready = sorted(k for k in keys if not pending[k])
    while ready:
        current = ready.pop(0)
        order.append(current)
        newly = []
        for k in keys:
            if current in pending[k]:
                pending[k].discard(current)
                if not pending[k]:
                    newly.append(k)
        ready = sorted(set(ready) | set(newly))
    return order


# ---------------------------------------------------------------------------
# Resource-constrained forecast
# ---------------------------------------------------------------------------


def _order_key(state, item):
    """Allocation order within one person's day: already-started work first
    (work started in reality or earlier in this simulated schedule), then
    explicit priority (P0 highest; missing priority sorts last), then stable
    ticket-key order."""
    started = item["started"] or state["sim_started"]
    return (
        0 if started else 1,
        PRIORITY_RANK.get(item["priority"], UNRANKED_PRIORITY),
        item["key"],
    )


def schedule_program(inputs):
    """Deterministic resource-constrained forecast plus dependency-only
    critical path and milestone forecasts. Pure function of `inputs`."""
    as_of = _d(inputs["as_of_date"])
    items = {}
    for raw in inputs["work_items"]:
        item = {
            "key": raw["key"],
            "assignee": raw.get("assignee"),
            "status": raw["status"],
            "estimate_minutes": raw.get("estimate_minutes"),
            "remaining_minutes": raw.get("remaining_minutes"),
            "remaining_is_assumed": bool(raw.get("remaining_is_assumed")),
            "remaining_source": raw.get("remaining_source"),
            "external_blocker": bool(raw.get("external_blocker")),
            "started": bool(raw.get("started")),
            "priority": raw.get("priority"),
            "due_date": raw.get("due_date"),
            "completed_date": raw.get("completed_date"),
            "finish_not_before": raw.get("finish_not_before"),
        }
        items[item["key"]] = item

    edges = [
        (e["blocker"], e["blocked"])
        for e in inputs.get("dependencies", [])
        if e["blocker"] in items and e["blocked"] in items
    ]
    blockers_of = {}
    for blocker, blocked in edges:
        blockers_of.setdefault(blocked, set()).add(blocker)
    blockers_of = {k: sorted(v) for k, v in sorted(blockers_of.items())}

    cycle_keys = find_cycle_keys(items.keys(), edges)
    cycle_set = set(cycle_keys)

    # Capacity calendar. as_of_date means the beginning of that date: its own
    # capacity is available, strictly past dates supply none. The calendar's
    # last date is the forecast horizon; no capacity is invented beyond it.
    known_assignees = {row["assignee"] for row in inputs.get("capacity", [])}
    future_capacity = {}
    horizon = None
    for row in inputs.get("capacity", []):
        day = _d(row["date"])
        if day < as_of or not is_working_day(day) or row["minutes"] <= 0:
            continue
        per_person = future_capacity.setdefault(row["assignee"], {})
        per_person[day] = per_person.get(day, 0) + row["minutes"]
        if horizon is None or day > horizon:
            horizon = day

    # Bound the simulation's calendar walk (RC1-730): refuse rather than
    # iterate an unbounded span. Checked before any per-day work.
    if horizon is not None and (horizon - as_of).days > MAX_SCHEDULING_SPAN_DAYS:
        raise SchedulingSpanError(
            f"scheduling span from as_of {as_of.isoformat()} to the capacity"
            f" horizon {horizon.isoformat()} exceeds"
            f" {MAX_SCHEDULING_SPAN_DAYS} days"
        )

    # Per-item simulation state.
    state = {}
    for key, item in items.items():
        remaining = item["remaining_minutes"]
        if item["status"] == "done":
            remaining = 0
        state[key] = {
            "remaining": remaining,
            "initial_remaining": remaining,
            "sim_started": False,
            "start_date": None,
            "finish_date": None,
            "assumptions": set(),
            "reasons": set(),
        }
        if item["remaining_is_assumed"] and remaining is not None:
            state[key]["assumptions"].add(A_REMAINING_DEFAULTED)
        if item["status"] == "done":
            if item["completed_date"]:
                state[key]["finish_date"] = _d(item["completed_date"])

    def dependencies_satisfied(key, day):
        for blocker in blockers_of.get(key, []):
            blocker_item = items[blocker]
            if blocker_item["status"] == "done":
                continue  # finished in the past; successors eligible from as_of
            finish = state[blocker]["finish_date"]
            if finish is None or finish >= day:
                return False
        return True

    def is_eligible(key, day):
        item = items[key]
        st = state[key]
        if item["status"] == "done" or st["finish_date"] is not None:
            return False
        if key in cycle_set or item["external_blocker"]:
            return False
        if st["remaining"] is None:
            return False
        if dependencies_satisfied(key, day):
            return True
        # Started work that is not blocked is factually underway, so observed
        # starts override dependency eligibility (recorded as an assumption).
        if item["started"] and item["status"] != "blocked":
            st["assumptions"].add(A_STARTED_OVERRIDES_DEPS)
            return True
        return False

    def mark_finished(key, day):
        st = state[key]
        constraint = items[key]["finish_not_before"]
        finish = day
        if constraint is not None and _d(constraint) > finish:
            # Finish-not-before delays the reported finish and downstream
            # eligibility without consuming capacity or inventing effort.
            finish = _d(constraint)
        st["finish_date"] = finish

    items_by_assignee = {}
    for key in sorted(items):
        assignee = items[key]["assignee"]
        if assignee is not None:
            items_by_assignee.setdefault(assignee, []).append(key)

    if horizon is not None:
        day = roll_to_working_day(as_of)
        while day <= horizon:
            # Items needing no further effort finish on the first day they are
            # eligible, consuming no capacity.
            for key in sorted(items):
                st = state[key]
                if (
                    st["finish_date"] is None
                    and items[key]["status"] != "done"
                    and st["remaining"] == 0
                    and is_eligible(key, day)
                ):
                    mark_finished(key, day)
            for assignee in sorted(future_capacity):
                available = future_capacity[assignee].get(day, 0)
                if available <= 0:
                    continue
                eligible = [
                    k
                    for k in items_by_assignee.get(assignee, [])
                    if is_eligible(k, day) and state[k]["remaining"]
                ]
                eligible.sort(key=lambda k: _order_key(state[k], items[k]))
                for key in eligible:
                    if available <= 0:
                        break
                    st = state[key]
                    take = min(st["remaining"], available)
                    st["remaining"] -= take
                    available -= take
                    st["sim_started"] = True
                    if st["start_date"] is None:
                        st["start_date"] = day
                    if st["remaining"] == 0:
                        mark_finished(key, day)
            day = next_working_day(day)

    # ---- classification ---------------------------------------------------
    unknown_by_assignee = {}
    for key in sorted(items):
        item = items[key]
        st = state[key]
        if item["status"] == "done":
            continue
        if key in cycle_set:
            st["reasons"].add(R_DEPENDENCY_CYCLE)
        if item["external_blocker"]:
            st["reasons"].add(R_UNKNOWN_BLOCKER)
        if st["remaining"] is None:
            st["reasons"].add(R_MISSING_REMAINING)
            if item["assignee"] is not None:
                unknown_by_assignee.setdefault(item["assignee"], []).append(key)
        if item["assignee"] is None or item["assignee"] not in known_assignees:
            st["reasons"].add(R_MISSING_CAPACITY)
        if st["finish_date"] is None and not st["reasons"]:
            # Known work, known person, no structural blocker: either the
            # calendar ran out mid-work or upstream never finished.
            if st["sim_started"] or (
                horizon is not None and dependencies_satisfied(key, horizon)
            ):
                st["reasons"].add(R_CALENDAR_EXHAUSTED)
            else:
                blockers_unfinished = [
                    b
                    for b in blockers_of.get(key, [])
                    if items[b]["status"] != "done"
                    and state[b]["finish_date"] is None
                ]
                if blockers_unfinished:
                    st["reasons"].add(R_UPSTREAM_INCOMPLETE)
                else:
                    st["reasons"].add(R_CALENDAR_EXHAUSTED)

    # Unknown work competing for the same person's capacity makes that
    # person's other forecasts assumption-dependent.
    for assignee, unknown_keys in sorted(unknown_by_assignee.items()):
        for key in items_by_assignee.get(assignee, []):
            st = state[key]
            if (
                key not in unknown_keys
                and items[key]["status"] != "done"
                and st["finish_date"] is not None
            ):
                st["assumptions"].add(A_UNKNOWN_COMPETING)

    # Propagate uncertainty downstream in topological order.
    level = {}
    order = _topological_order(
        [k for k in items if k not in cycle_set], blockers_of
    )
    for key in cycle_keys:
        level[key] = 2
    for key in order:
        item = items[key]
        st = state[key]
        if item["status"] == "done":
            level[key] = 0
            continue
        own = 2 if st["reasons"] else (1 if st["assumptions"] else 0)
        upstream = 0
        for blocker in blockers_of.get(key, []):
            if items[blocker]["status"] == "done":
                continue
            upstream = max(upstream, level.get(blocker, 0))
        if upstream >= 2 and st["finish_date"] is None:
            st["reasons"].add(R_UPSTREAM_INCOMPLETE)
            own = 2
        elif upstream == 1:
            st["assumptions"].add(A_UPSTREAM_ASSUMPTION)
            own = max(own, 1)
        elif upstream >= 2:
            # Scheduled anyway (observed start overrode the dependency), but
            # the upstream uncertainty still taints the date.
            st["assumptions"].add(A_UPSTREAM_ASSUMPTION)
            own = max(own, 1)
        level[key] = own

    item_results = {}
    for key in sorted(items):
        item = items[key]
        st = state[key]
        finish = st["finish_date"]
        due = _d(item["due_date"]) if item["due_date"] else None
        item_results[key] = {
            "key": key,
            "assignee": item["assignee"],
            "status": item["status"],
            "remaining_minutes_input": item["remaining_minutes"],
            "remaining_source": item["remaining_source"],
            "start_date": st["start_date"].isoformat() if st["start_date"] else None,
            "finish_date": finish.isoformat() if finish else None,
            "completeness": _BY_LEVEL[level.get(key, 0)],
            "reasons": sorted(st["reasons"]),
            "assumptions": sorted(st["assumptions"]),
            "due_date": item["due_date"],
            "overdue_at_as_of": bool(
                due and item["status"] != "done" and due < as_of
            ),
            "forecast_beyond_due": bool(due and finish and finish > due),
        }

    # ---- overcommitment ---------------------------------------------------
    overcommitment = []
    for assignee in sorted(items_by_assignee):
        unfinished = [
            {"key": k, "remaining_minutes": state[k]["remaining"]}
            for k in items_by_assignee[assignee]
            if R_CALENDAR_EXHAUSTED in state[k]["reasons"]
            and state[k]["remaining"] is not None
        ]
        if unfinished:
            overcommitment.append(
                {
                    "assignee": assignee,
                    "unfinished": unfinished,
                    "remaining_minutes_total": sum(
                        u["remaining_minutes"] for u in unfinished
                    ),
                }
            )

    critical_path = _dependency_only_critical_path(
        items, blockers_of, cycle_set, state, as_of
    )

    milestones = _milestone_forecasts(
        inputs.get("milestones", []), items, item_results, as_of
    )

    return {
        "as_of_date": inputs["as_of_date"],
        "horizon_end": horizon.isoformat() if horizon else None,
        "cycles": cycle_keys,
        "items": item_results,
        "overcommitment": overcommitment,
        "unknown_work_by_assignee": {
            a: sorted(keys) for a, keys in sorted(unknown_by_assignee.items())
        },
        "critical_path": critical_path,
        "milestones": milestones,
    }


# ---------------------------------------------------------------------------
# Dependency-only critical path and slack
# ---------------------------------------------------------------------------


def _dependency_only_critical_path(items, blockers_of, cycle_set, state, as_of):
    """Classic forward/backward pass over the dependency graph alone.

    Durations assume one dedicated effort-day (480 minutes) per working day,
    ignoring shared capacity, sprint boundaries, and external blockers - a
    documented assumption, so dependency slack is never presented as a
    guarantee that a slip is harmless under shared capacity."""
    included = [
        k for k in sorted(items) if items[k]["status"] != "done" and k not in cycle_set
    ]
    durations = {}
    for key in included:
        remaining = state[key]["initial_remaining"]
        if remaining is None:
            durations[key] = None
        elif remaining <= 0:
            durations[key] = 0
        else:
            durations[key] = -(-remaining // MINUTES_PER_EFFORT_DAY)  # ceil

    order = _topological_order(included, blockers_of)
    es, ef = {}, {}
    for key in order:
        start = 0
        unknown_upstream = False
        for blocker in blockers_of.get(key, []):
            if blocker not in durations:
                continue  # done or cycle member: imposes no forward constraint
            if ef.get(blocker) is None:
                unknown_upstream = True
            else:
                start = max(start, ef[blocker])
        es[key] = None if unknown_upstream else start
        if es[key] is None or durations[key] is None:
            ef[key] = None
        else:
            ef[key] = es[key] + durations[key]

    known_ef = [v for v in ef.values() if v is not None]
    project_end = max(known_ef) if known_ef else 0

    successors_of = {}
    for key in included:
        for blocker in blockers_of.get(key, []):
            if blocker in durations:
                successors_of.setdefault(blocker, []).append(key)

    lf, slack = {}, {}
    for key in reversed(order):
        succ = successors_of.get(key, [])
        if not succ:
            lf[key] = project_end
        else:
            latest = None
            for s in succ:
                if lf.get(s) is None or durations[s] is None:
                    latest = None
                    break
                candidate = lf[s] - durations[s]
                latest = candidate if latest is None else min(latest, candidate)
            lf[key] = latest
        if lf[key] is None or ef.get(key) is None:
            slack[key] = None
        else:
            slack[key] = lf[key] - ef[key]

    anchor = roll_to_working_day(as_of)
    item_rows = {}
    for key in included:
        duration = durations[key]
        start_offset = es[key]
        row = {
            "key": key,
            "duration_days": duration,
            "earliest_start": (
                add_working_days(anchor, start_offset).isoformat()
                if start_offset is not None
                else None
            ),
            "earliest_finish": None,
            "slack_days": slack[key],
            "on_critical_path": slack[key] == 0 and duration is not None,
            "completeness": INCOMPLETE if duration is None else COMPLETE,
            "reasons": [R_MISSING_REMAINING] if duration is None else [],
        }
        if start_offset is not None and duration is not None:
            finish_offset = start_offset if duration == 0 else start_offset + duration - 1
            row["earliest_finish"] = add_working_days(anchor, finish_offset).isoformat()
        item_rows[key] = row

    return {
        "items": item_rows,
        "critical_keys": sorted(
            k for k, row in item_rows.items() if row["on_critical_path"]
        ),
        "project_end_offset_days": project_end,
        "assumptions": [A_DEPENDENCY_ONLY_DURATION],
        "note": (
            "Dependency-only: durations assume one dedicated 480-minute "
            "effort-day per working day and ignore shared capacity; slack "
            "here is not a guarantee that a slip is harmless under shared "
            "capacity (see the resource-constrained forecast)."
        ),
    }


# ---------------------------------------------------------------------------
# Milestone forecasts
# ---------------------------------------------------------------------------


def _milestone_forecasts(milestones, items, item_results, as_of):
    results = {}
    for milestone in milestones:
        keys = sorted(k for k in milestone["story_keys"] if k in items)
        worst = 0
        finishes = []
        reasons = {}
        assumptions = set()
        for key in keys:
            row = item_results[key]
            worst = max(worst, _LEVEL[row["completeness"]])
            assumptions.update(row["assumptions"])
            if row["finish_date"] is not None:
                finishes.append(_d(row["finish_date"]))
            elif items[key]["status"] != "done":
                for code in row["reasons"] or [R_UPSTREAM_INCOMPLETE]:
                    reasons.setdefault(code, []).append(key)
        known_finish = max(finishes) if finishes else None
        target = _d(milestone["target_date"]) if milestone.get("target_date") else None

        incomplete = worst >= 2 or any(
            item_results[k]["finish_date"] is None
            for k in keys
            if items[k]["status"] != "done"
        )
        entry = {
            "id": milestone["id"],
            "target_date": milestone.get("target_date"),
            "story_keys": keys,
            "completeness": _BY_LEVEL[2 if incomplete else worst],
            "reasons": [
                {"code": code, "story_keys": sorted(ks)}
                for code, ks in sorted(reasons.items())
            ],
            "assumptions": sorted(assumptions),
            "projected_finish": None,
            "slip_days": None,
            "known_work_finish": None,
            "known_work_is_lower_bound": False,
        }
        if incomplete:
            # Required work is unknown: no full completion forecast. The
            # known-work date is exposed only as an explicitly labeled
            # lower bound.
            if known_finish is not None:
                entry["known_work_finish"] = known_finish.isoformat()
                entry["known_work_is_lower_bound"] = True
        elif known_finish is not None:
            entry["projected_finish"] = known_finish.isoformat()
            if target is not None:
                entry["slip_days"] = (known_finish - target).days
        results[milestone["id"]] = entry
    return results


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def apply_scenario(inputs, scenario):
    """Run baseline and scenario forecasts and diff them.

    The change kinds stay distinct (RC1-707/708/710 preserve this):
      - target_date_changes: {key: iso} - story due dates or milestone
        targets. Targets only: overdue/slip comparisons move, the schedule
        does not.
      - finish_delays: {key: {"working_days": n}} or {key: {"not_before":
        iso}} - a reported finish delay, modeled as finish-not-before
        relative to the baseline forecast. Delays downstream eligibility
        without inventing effort.
      - added_effort_minutes: {key: minutes} - additional work; increases
        remaining effort and consumes capacity.
      - remaining_overrides: {key: minutes} - hypothetical explicit
        remaining effort (RC1-707). Replaces the item's remaining effort in
        the scenario only (the baseline keeps its stored value), with
        provenance "override". Applied before added_effort_minutes, so an
        override plus added effort means "remaining is X, plus Y more".
        Ignored for done work, which stays at zero remaining.

    Ambiguous wording ("push it out a week") must be resolved into one of
    these by the chat layer before calling this function.
    """
    scenario = scenario or {}
    target_changes = scenario.get("target_date_changes", {})
    finish_delays = scenario.get("finish_delays", {})
    added_effort = scenario.get("added_effort_minutes", {})
    remaining_overrides = scenario.get("remaining_overrides", {})

    baseline = schedule_program(inputs)
    notes = []

    scen_items = []
    for raw in inputs["work_items"]:
        item = dict(raw)
        key = item["key"]
        if key in target_changes:
            item["due_date"] = target_changes[key]
        if key in remaining_overrides:
            if item["status"] == "done":
                notes.append(
                    {
                        "code": "remaining_override_on_done",
                        "key": key,
                        "detail": "done work keeps zero remaining; override ignored",
                    }
                )
            else:
                item["remaining_minutes"] = remaining_overrides[key]
                item["remaining_is_assumed"] = False
                item["remaining_source"] = "override"
        if key in added_effort:
            if item.get("remaining_minutes") is None:
                notes.append(
                    {
                        "code": "added_effort_on_unknown_remaining",
                        "key": key,
                        "detail": "remaining effort unknown; addition not applied",
                    }
                )
            else:
                item["remaining_minutes"] = (
                    item["remaining_minutes"] + added_effort[key]
                )
        if key in finish_delays:
            spec = finish_delays[key]
            if "not_before" in spec:
                item["finish_not_before"] = spec["not_before"]
            else:
                base_finish = baseline["items"][key]["finish_date"]
                if base_finish is None:
                    notes.append(
                        {
                            "code": "finish_delay_without_baseline",
                            "key": key,
                            "detail": "no baseline finish to delay from",
                        }
                    )
                else:
                    item["finish_not_before"] = add_working_days(
                        _d(base_finish), spec["working_days"]
                    ).isoformat()
        scen_items.append(item)

    scen_inputs = {
        "as_of_date": inputs["as_of_date"],
        "work_items": scen_items,
        "dependencies": inputs.get("dependencies", []),
        "capacity": inputs.get("capacity", []),
        "milestones": [
            {**m, "target_date": target_changes.get(m["id"], m.get("target_date"))}
            for m in inputs.get("milestones", [])
        ],
    }
    scenario_result = schedule_program(scen_inputs)

    item_diffs = {}
    for key in sorted(baseline["items"]):
        before = baseline["items"][key]
        after = scenario_result["items"][key]
        changed = {}
        for field in (
            "finish_date",
            "start_date",
            "completeness",
            "overdue_at_as_of",
            "forecast_beyond_due",
            "due_date",
        ):
            if before[field] != after[field]:
                changed[field] = {"baseline": before[field], "scenario": after[field]}
        if changed:
            if before["finish_date"] and after["finish_date"]:
                changed["delta_calendar_days"] = (
                    _d(after["finish_date"]) - _d(before["finish_date"])
                ).days
            item_diffs[key] = changed

    milestone_diffs = {}
    for mid in sorted(baseline["milestones"]):
        before = baseline["milestones"][mid]
        after = scenario_result["milestones"][mid]
        changed = {}
        for field in (
            "projected_finish",
            "slip_days",
            "known_work_finish",
            "completeness",
            "target_date",
        ):
            if before[field] != after[field]:
                changed[field] = {"baseline": before[field], "scenario": after[field]}
        if changed:
            milestone_diffs[mid] = changed

    return {
        "baseline": baseline,
        "scenario": scenario_result,
        "diff": {"items": item_diffs, "milestones": milestone_diffs, "notes": notes},
    }
