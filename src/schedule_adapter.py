"""Adapter from the RC1-705 program store to RC1-706 engine inputs.

RC1-705 stores effort in days (stories.estimate_days, sprint_capacity.
capacity_days) and carries no explicit remaining effort. The scheduling
engine works in integer minutes. This module is the one documented
conversion between the two (docs/scheduling.md):

  - One effort-day = 480 minutes. Days convert as round(days * 480); every
    emitted value is an int (Workers RPC turns 3.0 into 3, see ADR-001).
  - Remaining effort: done -> 0 (actual completion date preserved); backlog
    -> defaulted to the total estimate, recorded as an assumption; any other
    status -> unknown (None) unless an explicit value arrives via
    `remaining_overrides`. Elapsed time is never used to infer completion.
  - A changed total estimate never overwrites an explicit remaining value:
    overrides win over every default, and estimate only feeds the backlog
    default when no override exists.
  - Sprint capacity is distributed evenly across the sprint's weekdays; the
    integer remainder goes one minute at a time to the earliest weekdays.

Like program_store, every function takes the `db` adapter protocol
(db.exec(query, *params) -> list[dict]) so pytest exercises the same SQL the
Durable Object runs. The engine itself (src/scheduler.py) stays pure.
"""

from __future__ import annotations

from datetime import date, timedelta

from scheduler import MINUTES_PER_EFFORT_DAY, is_working_day


def minutes_from_days(days):
    """Documented day -> minute conversion. None passes through."""
    if days is None:
        return None
    return int(round(days * MINUTES_PER_EFFORT_DAY))


def distribute_sprint_capacity(starts_on, ends_on, capacity_days):
    """Spread one member's sprint capacity over the sprint's weekdays.

    Returns {iso_date: minutes}. Even split of round(capacity_days * 480)
    minutes; the integer remainder is assigned one minute at a time to the
    earliest weekdays (the stable, documented order). An empty dict means
    the sprint window has no weekdays.
    """
    start = date.fromisoformat(starts_on)
    end = date.fromisoformat(ends_on)
    weekdays = []
    day = start
    while day <= end:
        if is_working_day(day):
            weekdays.append(day)
        day = day + timedelta(days=1)
    if not weekdays:
        return {}
    total = minutes_from_days(capacity_days)
    base, remainder = divmod(total, len(weekdays))
    return {
        d.isoformat(): base + (1 if i < remainder else 0)
        for i, d in enumerate(weekdays)
    }


STARTED_STATUSES = ("in_progress", "blocked", "in_review")


def engine_inputs_from_db(db, as_of_date, remaining_overrides=None):
    """Build scheduler.schedule_program inputs from the program store.

    remaining_overrides: {story_key: remaining_minutes} - explicit remaining
    effort. An override is authoritative and is never recomputed from the
    estimate.

    Explicit remaining effort is resolved in precedence order, and each work
    item records its provenance in remaining_source:
      "override"         - the remaining_overrides argument (strongest)
      "owner_report"     - the remaining_reports table (seeded from
                           remaining_fixtures; RC1-707 proposals will update
                           it with an audited history trail)
      "done"             - completed work: zero remaining
      "estimate_default" - backlog defaulted to the total estimate (recorded
                           as an assumption)
      None               - unknown: never guessed from elapsed time
    """
    remaining_overrides = remaining_overrides or {}
    owner_reports = {
        row["story_key"]: row["remaining_minutes"]
        for row in db.exec(
            "SELECT story_key, remaining_minutes FROM remaining_reports"
        )
    }
    # Owner-reported finish constraints (RC1-707): applied proposals persist
    # "will not finish before" facts here; they feed the engine's
    # finish_not_before input. Empty table = no constraints (RC1-706 behavior).
    finish_constraints = {
        row["story_key"]: row["not_before"]
        for row in db.exec("SELECT story_key, not_before FROM finish_constraints")
    }

    story_rows = db.exec(
        "SELECT key, assignee_id, status, estimate_days, priority,"
        " due_date, completed_at FROM stories ORDER BY key"
    )
    dep_rows = db.exec(
        "SELECT blocker_key, blocked_key FROM dependencies"
        " ORDER BY blocker_key, blocked_key"
    )
    status_by_key = {row["key"]: row["status"] for row in story_rows}
    unresolved_blockers = {}
    for row in dep_rows:
        if status_by_key.get(row["blocker_key"]) != "done":
            unresolved_blockers.setdefault(row["blocked_key"], []).append(
                row["blocker_key"]
            )

    work_items = []
    for row in story_rows:
        key = row["key"]
        status = row["status"]
        estimate_minutes = minutes_from_days(row["estimate_days"])
        remaining_is_assumed = False
        if key in remaining_overrides:
            remaining_minutes = remaining_overrides[key]
            remaining_source = "override"
        elif status == "done":
            remaining_minutes = 0
            remaining_source = "done"
        elif key in owner_reports:
            remaining_minutes = owner_reports[key]
            remaining_source = "owner_report"
        elif status == "backlog":
            remaining_minutes = estimate_minutes  # may be None: stays unknown
            remaining_is_assumed = estimate_minutes is not None
            remaining_source = "estimate_default" if remaining_is_assumed else None
        else:
            remaining_minutes = None  # explicit remaining required
            remaining_source = None
        work_items.append(
            {
                "key": key,
                "assignee": row["assignee_id"],
                "status": status,
                "estimate_minutes": estimate_minutes,
                "remaining_minutes": remaining_minutes,
                "remaining_is_assumed": remaining_is_assumed,
                "remaining_source": remaining_source,
                "external_blocker": (
                    status == "blocked" and key not in unresolved_blockers
                ),
                "started": status in STARTED_STATUSES,
                "priority": row["priority"],
                "due_date": row["due_date"],
                "completed_date": (
                    row["completed_at"][:10] if row["completed_at"] else None
                ),
                "finish_not_before": finish_constraints.get(key),
            }
        )

    capacity = []
    capacity_rows = db.exec(
        "SELECT sc.sprint_id, sc.member_id, sc.capacity_days,"
        " s.starts_on, s.ends_on"
        " FROM sprint_capacity sc JOIN sprints s ON s.id = sc.sprint_id"
        " ORDER BY s.starts_on, sc.member_id"
    )
    for row in capacity_rows:
        for day, minutes in distribute_sprint_capacity(
            row["starts_on"], row["ends_on"], row["capacity_days"]
        ).items():
            capacity.append(
                {"assignee": row["member_id"], "date": day, "minutes": minutes}
            )

    milestone_rows = db.exec(
        "SELECT id, target_date FROM milestones ORDER BY id"
    )
    milestones = []
    for row in milestone_rows:
        stories = db.exec(
            "SELECT st.key FROM milestone_epics me"
            " JOIN stories st ON st.epic_key = me.epic_key"
            " WHERE me.milestone_id = ? ORDER BY st.key",
            row["id"],
        )
        milestones.append(
            {
                "id": row["id"],
                "target_date": row["target_date"],
                "story_keys": [s["key"] for s in stories],
            }
        )

    return {
        "as_of_date": as_of_date,
        "work_items": work_items,
        "dependencies": [
            {"blocker": r["blocker_key"], "blocked": r["blocked_key"]}
            for r in dep_rows
        ],
        "capacity": capacity,
        "milestones": milestones,
    }
