"""Program board read model (RC1-710).

Pure Python over the program_store db adapter protocol, shared with pytest
via the sqlite3 twin; the Durable Object wires it to GET /api/board in
src/entry.py (viewer session required).

One call returns everything the board UI renders: epics with their stories,
each story merged with the deterministic forecast (start/finish dates,
evidence completeness with machine-readable reason and assumption codes,
critical-path membership and slack) and its dependency edges, plus milestone
forecasts, the dependency-only critical path, and the capacity warnings. The
payload is stamped with as_of_date and state_revision so the UI can say what
state it is looking at and flag proposals whose base revision has moved.

Forecast honesty rules carry through unchanged from the engine (RC1-706):
incomplete forecasts stay incomplete (reasons attached, known-work finishes
only ever labeled as lower bounds), assumption-dependent dates carry their
assumption codes, and nothing here recomputes or rounds a date the engine
produced.
"""

from __future__ import annotations

import json

import change_control
import program_store
import schedule_adapter
import scheduler


def board_view(db):
    """The full board payload. Raises Conflict when nothing is seeded."""
    as_of_date = program_store.get_meta(db).get("reference_date")
    if as_of_date is None:
        raise change_control.Conflict("no program data seeded", reason="not_seeded")

    inputs = schedule_adapter.engine_inputs_from_db(db, as_of_date)
    try:
        forecast = scheduler.schedule_program(inputs)
    except scheduler.SchedulingSpanError as exc:
        raise change_control.Invalid(str(exc))
    cp = forecast["critical_path"]

    blockers_of: dict[str, list[str]] = {}
    dependents_of: dict[str, list[str]] = {}
    for row in db.exec(
        "SELECT blocker_key, blocked_key FROM dependencies"
        " ORDER BY blocker_key, blocked_key"
    ):
        blockers_of.setdefault(row["blocked_key"], []).append(row["blocker_key"])
        dependents_of.setdefault(row["blocker_key"], []).append(row["blocked_key"])

    story_rows = db.exec(
        "SELECT s.*, t.name AS assignee_name FROM stories s"
        " LEFT JOIN team t ON t.id = s.assignee_id ORDER BY s.key"
    )
    status_by_key = {row["key"]: row["status"] for row in story_rows}

    stories_by_epic: dict[str, list[dict]] = {}
    for row in story_rows:
        key = row["key"]
        item = forecast["items"].get(key, {})
        cp_item = cp["items"].get(key, {})
        blockers = blockers_of.get(key, [])
        stories_by_epic.setdefault(row["epic_key"], []).append(
            {
                "key": key,
                "title": row["title"],
                "status": row["status"],
                "assignee_id": row["assignee_id"],
                "assignee_name": row["assignee_name"],
                "priority": row["priority"],
                "labels": json.loads(row["labels"]),
                "estimate_days": row["estimate_days"],
                "due_date": row["due_date"],
                "sprint_id": row["sprint_id"],
                "blockers": blockers,
                "dependents": dependents_of.get(key, []),
                "unresolved_blockers": [
                    b for b in blockers if status_by_key.get(b) != "done"
                ],
                "forecast": {
                    "start_date": item.get("start_date"),
                    "finish_date": item.get("finish_date"),
                    "completeness": item.get("completeness"),
                    "reasons": item.get("reasons", []),
                    "assumptions": item.get("assumptions", []),
                    "remaining_minutes": item.get("remaining_minutes_input"),
                    "remaining_source": item.get("remaining_source"),
                    "overdue_at_as_of": item.get("overdue_at_as_of", False),
                    "forecast_beyond_due": item.get("forecast_beyond_due", False),
                    "on_critical_path": bool(cp_item.get("on_critical_path")),
                    "slack_days": cp_item.get("slack_days"),
                },
            }
        )

    epics = []
    for row in db.exec(
        "SELECT e.*, t.name AS owner_name FROM epics e"
        " LEFT JOIN team t ON t.id = e.owner_id ORDER BY e.key"
    ):
        stories = stories_by_epic.get(row["key"], [])
        status_counts = {status: 0 for status in program_store.STORY_STATUSES}
        for story in stories:
            status_counts[story["status"]] += 1
        total = len(stories)
        done = status_counts["done"]
        epics.append(
            {
                "key": row["key"],
                "name": row["name"],
                "goal": row["goal"],
                "status": row["status"],
                "owner_id": row["owner_id"],
                "owner_name": row["owner_name"],
                "target_date": row["target_date"],
                "rollup": {
                    "stories_total": total,
                    "status_counts": status_counts,
                    "percent_complete": (
                        round(100.0 * done / total, 1) if total else 0.0
                    ),
                    "unestimated_count": sum(
                        1 for s in stories if s["estimate_days"] is None
                    ),
                    "incomplete_forecasts": sum(
                        1
                        for s in stories
                        if s["status"] != "done"
                        and s["forecast"]["completeness"] == scheduler.INCOMPLETE
                    ),
                },
                "stories": stories,
            }
        )

    milestone_names = {
        row["id"]: row["name"] for row in db.exec("SELECT id, name FROM milestones")
    }
    milestone_epics: dict[str, list[str]] = {}
    for row in db.exec(
        "SELECT milestone_id, epic_key FROM milestone_epics ORDER BY epic_key"
    ):
        milestone_epics.setdefault(row["milestone_id"], []).append(row["epic_key"])
    milestones = []
    for mid in sorted(forecast["milestones"]):
        entry = dict(forecast["milestones"][mid])
        entry["name"] = milestone_names.get(mid)
        entry["epic_keys"] = milestone_epics.get(mid, [])
        milestones.append(entry)

    return {
        "as_of_date": as_of_date,
        "state_revision": program_store.get_revision(db),
        "epics": epics,
        "milestones": milestones,
        "critical_path": {
            "critical_keys": cp["critical_keys"],
            "assumptions": cp["assumptions"],
            "note": cp["note"],
        },
        "overcommitment": forecast["overcommitment"],
        "unknown_work_by_assignee": forecast["unknown_work_by_assignee"],
        "cycles": forecast["cycles"],
    }
