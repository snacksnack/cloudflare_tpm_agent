"""Scheduling engine tests (RC1-706): determinism, calendar and capacity
conventions, remaining-effort rules, uncertainty propagation, scenarios, and
dependency-only critical path - all against hand-built inputs.

Date anchors: 2026-12-07 is a Monday; 2026-12-11 is the Friday of that week;
2026-12-14 the following Monday.
"""

import copy
import json
from datetime import date, timedelta

import scheduler
from scheduler import apply_scenario, schedule_program

MON = "2026-12-07"
TUE = "2026-12-08"
WED = "2026-12-09"
THU = "2026-12-10"
FRI = "2026-12-11"
MON2 = "2026-12-14"
TUE2 = "2026-12-15"
WED2 = "2026-12-16"
THU2 = "2026-12-17"


def item(key, assignee="alice", status="backlog", remaining=480, **overrides):
    base = {
        "key": key,
        "assignee": assignee,
        "status": status,
        "estimate_minutes": remaining,
        "remaining_minutes": remaining,
        "remaining_is_assumed": False,
        "external_blocker": False,
        "started": status in ("in_progress", "blocked", "in_review"),
        "priority": "P2",
        "due_date": None,
        "completed_date": None,
        "finish_not_before": None,
    }
    base.update(overrides)
    return base


def cap(assignee, working_days, start=MON, minutes=480):
    """Capacity entries for the next `working_days` weekdays from `start`."""
    out = []
    day = date.fromisoformat(start)
    while len(out) < working_days:
        if day.weekday() < 5:
            out.append(
                {"assignee": assignee, "date": day.isoformat(), "minutes": minutes}
            )
        day += timedelta(days=1)
    return out


def deps(*pairs):
    return [{"blocker": b, "blocked": t} for b, t in pairs]


def run(work_items, dependencies=(), capacity=(), milestones=(), as_of=MON):
    return schedule_program(
        {
            "as_of_date": as_of,
            "work_items": list(work_items),
            "dependencies": list(dependencies),
            "capacity": list(capacity),
            "milestones": list(milestones),
        }
    )


# -- purity and determinism -------------------------------------------------


def test_same_inputs_same_output_and_inputs_unmutated():
    inputs = {
        "as_of_date": MON,
        "work_items": [
            item("A"),
            item("B", remaining=960),
            item("C", assignee="bob", status="in_progress", remaining=None),
        ],
        "dependencies": deps(("A", "B")),
        "capacity": cap("alice", 5) + cap("bob", 5),
        "milestones": [
            {"id": "m1", "target_date": FRI, "story_keys": ["A", "B", "C"]}
        ],
    }
    snapshot = copy.deepcopy(inputs)
    first = schedule_program(inputs)
    second = schedule_program(inputs)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert inputs == snapshot  # pure: inputs never mutated


# -- dependency structure ---------------------------------------------------


def test_cycle_detected_and_downstream_flagged():
    result = run(
        [item("A"), item("B"), item("C")],
        deps(("A", "B"), ("B", "A"), ("B", "C")),
        cap("alice", 5),
    )
    assert result["cycles"] == ["A", "B"]
    for key in ("A", "B"):
        assert result["items"][key]["completeness"] == "incomplete"
        assert "dependency_cycle" in result["items"][key]["reasons"]
        assert result["items"][key]["finish_date"] is None
    assert result["items"]["C"]["completeness"] == "incomplete"
    assert "upstream_forecast_incomplete" in result["items"]["C"]["reasons"]


def test_branching_dependencies_converge():
    # Diamond: A -> (B, C) -> D, each on its own person, one day of work each.
    result = run(
        [
            item("A"),
            item("B", assignee="bob"),
            item("C", assignee="carol"),
            item("D", assignee="dana"),
        ],
        deps(("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")),
        cap("alice", 5) + cap("bob", 5) + cap("carol", 5) + cap("dana", 5),
    )
    assert result["items"]["A"]["finish_date"] == MON
    assert result["items"]["B"]["finish_date"] == TUE
    assert result["items"]["C"]["finish_date"] == TUE
    assert result["items"]["D"]["finish_date"] == WED  # waits for both branches


def test_next_working_day_handoff_over_weekend():
    # A finishes Friday; its successor becomes eligible Monday, not Saturday.
    result = run(
        [item("A"), item("B", assignee="bob")],
        deps(("A", "B")),
        cap("alice", 1, start=FRI) + cap("bob", 5, start=FRI),
        as_of=FRI,
    )
    assert result["items"]["A"]["finish_date"] == FRI
    assert result["items"]["B"]["start_date"] == MON2
    assert result["items"]["B"]["finish_date"] == MON2


def test_no_same_day_handoff():
    # A finishes Monday; B starts Tuesday even though capacity is left Monday.
    result = run(
        [item("A", remaining=240), item("B", remaining=240)],
        deps(("A", "B")),
        cap("alice", 5),
    )
    assert result["items"]["A"]["finish_date"] == MON
    assert result["items"]["B"]["start_date"] == TUE


# -- calendar and capacity --------------------------------------------------


def test_work_spans_weekend():
    result = run([item("A", remaining=960)], (), cap("alice", 2, start=FRI), as_of=FRI)
    assert result["items"]["A"]["start_date"] == FRI
    assert result["items"]["A"]["finish_date"] == MON2


def test_mid_sprint_uses_only_remaining_dates():
    # Capacity exists Thu/Fri before as_of; it must not be compressed into
    # the future. Only Mon/Tue remain for 960 minutes of work.
    capacity = cap("alice", 2, start=THU.replace("12-10", "12-03")) + cap("alice", 2)
    result = run([item("A", remaining=960)], (), capacity, as_of=MON)
    assert result["items"]["A"]["start_date"] == MON
    assert result["items"]["A"]["finish_date"] == TUE


def test_capacity_horizon_exhaustion_reported_as_overcommitment():
    result = run([item("A", remaining=2400)], (), cap("alice", 2))
    row = result["items"]["A"]
    assert row["finish_date"] is None
    assert row["completeness"] == "incomplete"
    assert "capacity_calendar_exhausted" in row["reasons"]
    assert result["overcommitment"] == [
        {
            "assignee": "alice",
            "unfinished": [{"key": "A", "remaining_minutes": 1440}],
            "remaining_minutes_total": 1440,
        }
    ]
    assert result["horizon_end"] == TUE


def test_missing_assignee_capacity():
    unassigned = run([item("A", assignee=None)], (), cap("alice", 5))
    assert unassigned["items"]["A"]["completeness"] == "incomplete"
    assert "missing_assignee_capacity" in unassigned["items"]["A"]["reasons"]
    no_calendar = run([item("A", assignee="ghost")], (), cap("alice", 5))
    assert "missing_assignee_capacity" in no_calendar["items"]["A"]["reasons"]


# -- allocation order -------------------------------------------------------


def test_stable_tie_breaking_key_order_then_priority():
    # Same priority: key order. Different priority: P0 before P2.
    result = run([item("X"), item("Y")], (), cap("alice", 5))
    assert result["items"]["X"]["finish_date"] == MON
    assert result["items"]["Y"]["finish_date"] == TUE
    result = run([item("X"), item("W", priority="P0")], (), cap("alice", 5))
    assert result["items"]["W"]["finish_date"] == MON
    assert result["items"]["X"]["finish_date"] == TUE


def test_already_started_work_precedes_higher_priority_backlog():
    result = run(
        [
            item("W", priority="P0"),
            item("Z", status="in_progress", priority="P3", remaining=480),
        ],
        (),
        cap("alice", 5),
    )
    assert result["items"]["Z"]["finish_date"] == MON
    assert result["items"]["W"]["finish_date"] == TUE


def test_shared_assignee_contention_vs_parallelism():
    shared = run([item("A"), item("B")], (), cap("alice", 5))
    assert shared["items"]["A"]["finish_date"] == MON
    assert shared["items"]["B"]["finish_date"] == TUE
    parallel = run(
        [item("A"), item("B", assignee="bob")],
        (),
        cap("alice", 5) + cap("bob", 5),
    )
    assert parallel["items"]["A"]["finish_date"] == MON
    assert parallel["items"]["B"]["finish_date"] == MON


# -- remaining effort rules -------------------------------------------------


def test_backlog_default_recorded_as_assumption():
    result = run([item("A", remaining_is_assumed=True)], (), cap("alice", 5))
    row = result["items"]["A"]
    assert row["finish_date"] == MON
    assert row["completeness"] == "assumption_dependent"
    assert "remaining_defaulted_to_estimate" in row["assumptions"]


def test_explicit_remaining_wins_over_estimate():
    # A larger total estimate never overwrites explicit remaining effort.
    result = run(
        [item("A", status="in_progress", remaining=480, estimate_minutes=4800)],
        (),
        cap("alice", 5),
    )
    assert result["items"]["A"]["finish_date"] == MON
    assert result["items"]["A"]["completeness"] == "complete"


def test_unknown_remaining_never_treated_as_zero():
    result = run(
        [
            item("A", status="in_progress", remaining=None),
            item("B"),
            item("C", assignee="bob"),
        ],
        deps(("A", "B")),
        cap("alice", 5) + cap("bob", 5),
    )
    unknown = result["items"]["A"]
    assert unknown["finish_date"] is None
    assert unknown["completeness"] == "incomplete"
    assert "missing_remaining_effort" in unknown["reasons"]
    # Dependent work inherits the uncertainty.
    assert result["items"]["B"]["completeness"] == "incomplete"
    assert "upstream_forecast_incomplete" in result["items"]["B"]["reasons"]
    # Unaffected assignee stays complete.
    assert result["items"]["C"]["completeness"] == "complete"
    assert result["unknown_work_by_assignee"] == {"alice": ["A"]}


def test_unknown_work_flags_assignee_mates_as_assumption_dependent():
    result = run(
        [item("A", status="in_progress", remaining=None), item("B")],
        (),
        cap("alice", 5),
    )
    mate = result["items"]["B"]
    assert mate["finish_date"] == MON  # schedules, but the date is tainted
    assert mate["completeness"] == "assumption_dependent"
    assert "unknown_competing_work" in mate["assumptions"]


def test_done_story_preserves_actual_completion_date():
    result = run(
        [
            item("A", status="done", remaining=0, completed_date="2026-11-20"),
            item("B"),
        ],
        deps(("A", "B")),
        cap("alice", 5),
    )
    assert result["items"]["A"]["finish_date"] == "2026-11-20"
    assert result["items"]["A"]["completeness"] == "complete"
    assert result["items"]["B"]["finish_date"] == MON  # eligible from as_of


def test_zero_remaining_item_finishes_without_consuming_capacity():
    result = run(
        [item("A", status="in_review", remaining=0), item("B")],
        (),
        cap("alice", 5),
    )
    assert result["items"]["A"]["finish_date"] == MON
    assert result["items"]["B"]["finish_date"] == MON  # full day still available


def test_external_blocker_vs_known_dependency():
    result = run(
        [
            item("X", status="blocked", external_blocker=True, remaining=480),
            item("A", status="in_progress", remaining=480),
            item("Y", status="blocked", assignee="bob", remaining=480),
        ],
        deps(("A", "Y")),
        cap("alice", 5) + cap("bob", 5),
    )
    external = result["items"]["X"]
    assert external["finish_date"] is None
    assert external["completeness"] == "incomplete"
    assert "unknown_blocker_resolution" in external["reasons"]
    # A known dependency yields eligibility once the blocker finishes.
    assert result["items"]["A"]["finish_date"] == MON
    assert result["items"]["Y"]["start_date"] == TUE
    assert result["items"]["Y"]["finish_date"] == TUE


def test_started_work_overrides_unfinished_dependency():
    result = run(
        [
            item("A", status="in_progress", remaining=None),
            item("B", status="in_progress", remaining=480, assignee="bob"),
        ],
        deps(("A", "B")),
        cap("alice", 5) + cap("bob", 5),
    )
    row = result["items"]["B"]
    assert row["finish_date"] == MON  # factually underway despite the blocker
    assert "started_overrides_dependencies" in row["assumptions"]
    assert row["completeness"] == "assumption_dependent"


# -- scenarios --------------------------------------------------------------


def _scenario_fixture():
    return {
        "as_of_date": MON,
        "work_items": [
            item("A", due_date=WED),
            item("B", assignee="bob"),
            item("C"),
        ],
        "dependencies": deps(("A", "B")),
        "capacity": cap("alice", 8) + cap("bob", 8),
        "milestones": [
            {"id": "launch", "target_date": FRI, "story_keys": ["A", "B", "C"]}
        ],
    }


def test_target_only_change_moves_comparisons_not_schedule():
    outcome = apply_scenario(
        _scenario_fixture(), {"target_date_changes": {"A": "2026-12-04"}}
    )
    base, scen = outcome["baseline"]["items"]["A"], outcome["scenario"]["items"]["A"]
    assert base["finish_date"] == scen["finish_date"] == MON
    assert base["forecast_beyond_due"] is False
    assert scen["forecast_beyond_due"] is True
    assert scen["overdue_at_as_of"] is True
    diff = outcome["diff"]["items"]["A"]
    assert "finish_date" not in diff and "due_date" in diff
    # Milestone target change: slip comparison moves, projection does not.
    milestone_outcome = apply_scenario(
        _scenario_fixture(), {"target_date_changes": {"launch": THU}}
    )
    mdiff = milestone_outcome["diff"]["milestones"]["launch"]
    assert set(mdiff) == {"target_date", "slip_days"}


def test_finish_delay_shifts_downstream_without_new_effort():
    outcome = apply_scenario(
        _scenario_fixture(), {"finish_delays": {"A": {"working_days": 2}}}
    )
    assert outcome["baseline"]["items"]["A"]["finish_date"] == MON
    assert outcome["scenario"]["items"]["A"]["finish_date"] == WED
    # Downstream eligibility follows the delayed finish.
    assert outcome["baseline"]["items"]["B"]["finish_date"] == TUE
    assert outcome["scenario"]["items"]["B"]["finish_date"] == THU
    # No invented effort: the same person's other work is untouched.
    assert (
        outcome["baseline"]["items"]["C"]["finish_date"]
        == outcome["scenario"]["items"]["C"]["finish_date"]
        == TUE
    )
    assert outcome["diff"]["items"]["A"]["delta_calendar_days"] == 2


def test_added_effort_consumes_capacity():
    outcome = apply_scenario(
        _scenario_fixture(), {"added_effort_minutes": {"A": 480}}
    )
    assert outcome["scenario"]["items"]["A"]["finish_date"] == TUE
    # Contending work on the same person moves too: capacity was consumed.
    assert outcome["baseline"]["items"]["C"]["finish_date"] == TUE
    assert outcome["scenario"]["items"]["C"]["finish_date"] == WED


def test_added_effort_on_unknown_remaining_is_refused_with_note():
    fixture = _scenario_fixture()
    fixture["work_items"][0]["remaining_minutes"] = None
    fixture["work_items"][0]["status"] = "in_progress"
    outcome = apply_scenario(fixture, {"added_effort_minutes": {"A": 480}})
    assert outcome["scenario"]["items"]["A"]["finish_date"] is None
    assert outcome["diff"]["notes"][0]["code"] == "added_effort_on_unknown_remaining"


# -- dependency-only critical path and slack --------------------------------


def test_critical_path_ignores_capacity_and_reports_slack():
    # Chain A(1d) -> B(2d) -> D(1d); C(1d) -> D. All on one person, so the
    # capacity forecast contends, but the dependency-only view must not.
    result = run(
        [item("A"), item("B", remaining=960), item("C"), item("D")],
        deps(("A", "B"), ("B", "D"), ("C", "D")),
        cap("alice", 10),
    )
    cp = result["critical_path"]
    assert cp["critical_keys"] == ["A", "B", "D"]
    assert cp["items"]["C"]["slack_days"] == 2
    assert cp["project_end_offset_days"] == 4
    assert cp["items"]["A"]["earliest_start"] == MON
    assert cp["items"]["B"]["earliest_start"] == TUE
    assert cp["items"]["B"]["earliest_finish"] == WED
    assert cp["items"]["D"]["earliest_finish"] == THU
    assert "dependency_only_full_day_duration" in cp["assumptions"]
    assert "shared capacity" in cp["note"]
    # The capacity-constrained forecast for the same inputs is slower:
    # one person serializes A, B, C, D over five working days.
    assert result["items"]["D"]["finish_date"] == FRI


def test_critical_path_with_unknown_duration_is_incomplete():
    result = run(
        [item("A", status="in_progress", remaining=None), item("B")],
        deps(("A", "B")),
        cap("alice", 5),
    )
    cp = result["critical_path"]
    assert cp["items"]["A"]["completeness"] == "incomplete"
    assert cp["items"]["A"]["reasons"] == ["missing_remaining_effort"]
    assert cp["items"]["A"]["earliest_finish"] is None
    assert cp["items"]["B"]["earliest_start"] is None  # unknown upstream
    assert cp["items"]["B"]["slack_days"] is None


# -- milestones -------------------------------------------------------------


def test_milestone_complete_forecast_and_slip():
    result = run(
        [item("A"), item("B")],
        (),
        cap("alice", 5),
        milestones=[{"id": "m", "target_date": MON, "story_keys": ["A", "B"]}],
    )
    milestone = result["milestones"]["m"]
    assert milestone["completeness"] == "complete"
    assert milestone["projected_finish"] == TUE
    assert milestone["slip_days"] == 1
    assert milestone["known_work_is_lower_bound"] is False


def test_milestone_with_unknown_work_exposes_labeled_lower_bound():
    result = run(
        [item("A"), item("B", status="in_progress", remaining=None, assignee="bob")],
        (),
        cap("alice", 5) + cap("bob", 5),
        milestones=[{"id": "m", "target_date": FRI, "story_keys": ["A", "B"]}],
    )
    milestone = result["milestones"]["m"]
    assert milestone["completeness"] == "incomplete"
    assert milestone["projected_finish"] is None  # never the full forecast
    assert milestone["known_work_finish"] == MON
    assert milestone["known_work_is_lower_bound"] is True
    assert milestone["reasons"] == [
        {"code": "missing_remaining_effort", "story_keys": ["B"]}
    ]


def test_milestone_assumption_dependent_when_inputs_are():
    result = run(
        [item("A", remaining_is_assumed=True)],
        (),
        cap("alice", 5),
        milestones=[{"id": "m", "target_date": FRI, "story_keys": ["A"]}],
    )
    milestone = result["milestones"]["m"]
    assert milestone["completeness"] == "assumption_dependent"
    assert "remaining_defaulted_to_estimate" in milestone["assumptions"]
    assert milestone["projected_finish"] == MON


# -- helpers ----------------------------------------------------------------


def test_working_day_helpers():
    friday = date.fromisoformat(FRI)
    assert scheduler.next_working_day(friday).isoformat() == MON2
    assert scheduler.add_working_days(friday, 5).isoformat() == "2026-12-18"
    saturday = date.fromisoformat("2026-12-12")
    assert scheduler.roll_to_working_day(saturday).isoformat() == MON2
