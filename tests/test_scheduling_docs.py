"""Executable worked example from docs/scheduling.md (RC1-706). If this
test and the doc disagree, the doc is wrong."""

from scheduler import schedule_program


def _cap(assignee, minutes):
    # Mon 2026-12-07 .. Fri 2026-12-11
    days = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    return [{"assignee": assignee, "date": d, "minutes": minutes} for d in days]


def _story(key, assignee, status, estimate, remaining, assumed):
    return {
        "key": key,
        "assignee": assignee,
        "status": status,
        "estimate_minutes": estimate,
        "remaining_minutes": remaining,
        "remaining_is_assumed": assumed,
        "external_blocker": False,
        "started": status == "in_progress",
        "priority": "P2",
        "due_date": None,
        "completed_date": None,
        "finish_not_before": None,
    }


def test_worked_example_matches_doc():
    result = schedule_program(
        {
            "as_of_date": "2026-12-07",
            "work_items": [
                _story("T-1", "ana", "in_progress", 960, 480, False),
                _story("T-2", "ana", "backlog", 960, 960, True),
                _story("T-3", "ben", "backlog", 480, 480, True),
                _story("T-4", "ben", "backlog", 480, 480, True),
            ],
            "dependencies": [
                {"blocker": "T-1", "blocked": "T-2"},
                {"blocker": "T-2", "blocked": "T-4"},
            ],
            "capacity": _cap("ana", 480) + _cap("ben", 240),
            "milestones": [
                {
                    "id": "M",
                    "target_date": "2026-12-10",
                    "story_keys": ["T-1", "T-2", "T-3", "T-4"],
                }
            ],
        }
    )

    items = result["items"]
    assert items["T-1"]["finish_date"] == "2026-12-07"
    assert items["T-1"]["completeness"] == "complete"
    assert items["T-2"]["start_date"] == "2026-12-08"
    assert items["T-2"]["finish_date"] == "2026-12-09"
    assert items["T-2"]["completeness"] == "assumption_dependent"
    assert items["T-3"]["finish_date"] == "2026-12-08"
    assert items["T-4"]["start_date"] == "2026-12-10"
    assert items["T-4"]["finish_date"] == "2026-12-11"

    milestone = result["milestones"]["M"]
    assert milestone["projected_finish"] == "2026-12-11"
    assert milestone["slip_days"] == 1
    assert milestone["completeness"] == "assumption_dependent"

    cp = result["critical_path"]
    assert cp["critical_keys"] == ["T-1", "T-2", "T-4"]
    assert cp["items"]["T-3"]["slack_days"] == 3
    # Dependency-only earliest finish for T-4 is Thursday; the capacity
    # forecast says Friday - slack is not schedule safety.
    assert cp["items"]["T-4"]["earliest_finish"] == "2026-12-10"
