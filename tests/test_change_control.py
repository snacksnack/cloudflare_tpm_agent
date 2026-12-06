"""Scenarios, proposals, the apply pipeline, and server-side roles
(RC1-707), run against stdlib sqlite3 through the same adapter protocol and
SQL the Durable Object uses.

Covers the exit criteria: reproducible what-if diffs, approver-only apply,
viewer mutation attempts refused, the audit trail, the permission matrix,
and the proposal lifecycle including stale rejection, duplicate application,
Workflow retries, and concurrent edits.
"""

import json
import sqlite3

import pytest

import auth
import board
import change_control as cc
import fixture_sinks
import program_fixtures as pf
import program_store as store
import remaining_fixtures as rf
import schedule_adapter as adapter
import scheduler


class Sqlite3Adapter:
    """Test twin of the Durable Object's SQL adapter."""

    def __init__(self, conn):
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
        # The Durable Object's SQLite enforces foreign keys; stdlib
        # sqlite3 does not by default. Keep the twin honest.
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._in_transaction = False

    def exec(self, query, *params):
        cursor = self.conn.execute(query, params)
        rows = [dict(row) for row in cursor.fetchall()]
        if not self._in_transaction:
            self.conn.commit()
        return rows

    def transaction(self, fn):
        # Twin of DOSqlAdapter.transaction (storage.transactionSync): fn's
        # writes commit together, or roll back together when fn raises.
        self._in_transaction = True
        try:
            result = fn()
            self.conn.commit()
            return result
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self._in_transaction = False


VIEWER = {"id": "demo-viewer", "role": "viewer", "name": "Demo Viewer"}
PLANNER = {"id": "demo-planner", "role": "planner", "name": "Demo Planner"}
APPROVER = {"id": "demo-approver", "role": "approver", "name": "Demo Approver"}

T0 = "2026-12-01T12:00:00Z"
T1 = "2026-12-01T13:00:00Z"
T2 = "2026-12-01T14:00:00Z"

FLAGSHIP_SMALL = {"finish_delays": {"PC-23": {"working_days": 5}}}
FLAGSHIP_LARGE = {"finish_delays": {"PC-23": {"working_days": 10}}}


@pytest.fixture(scope="module")
def fx():
    return pf.generate_program()


@pytest.fixture(scope="module")
def report():
    return rf.generate_remaining_report()


@pytest.fixture()
def db(fx, report):
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(database).write(fx, remaining_report=report)
    return database


def _events(db, entity_key=None, event_type=None):
    return store.history(db, entity_key=entity_key, event_type=event_type, limit=500)


# ---------------------------------------------------------------------------
# State revision
# ---------------------------------------------------------------------------


def test_seed_sets_revision_one_and_wipes_change_control_rows(db, fx, report):
    assert store.get_revision(db) == 1
    cc.create_scenario(db, PLANNER, "draft", FLAGSHIP_SMALL, T0)
    cc.create_proposal(db, PLANNER, "p", T0, changes=FLAGSHIP_SMALL)
    fixture_sinks.StoreSink(db).write(fx, remaining_report=report)
    assert store.get_revision(db) == 1
    assert cc.list_scenarios(db) == []
    assert cc.list_proposals(db) == []


# ---------------------------------------------------------------------------
# Scenario CRUD (persisted overlays, remaining-effort overrides included)
# ---------------------------------------------------------------------------

ALL_KINDS = {
    "target_date_changes": {"PC-27": "2027-01-15", "march-launch": "2027-04-01"},
    "finish_delays": {"PC-23": {"working_days": 5}},
    "added_effort_minutes": {"PC-22": 480},
    "remaining_overrides": {"PC-21": 960},
}


def test_scenario_crud_round_trip(db):
    created = cc.create_scenario(db, PLANNER, "all kinds", ALL_KINDS, T0)
    assert created["id"] == "SCN-1"
    assert created["created_by"] == "demo-planner"
    # Scenario inputs persist, remaining-effort overrides included, and the
    # change kinds survive storage distinct and unmerged.
    assert created["changes"] == ALL_KINDS

    assert [s["id"] for s in cc.list_scenarios(db)] == ["SCN-1"]
    assert cc.get_scenario(db, "SCN-1")["name"] == "all kinds"

    updated = cc.update_scenario(
        db,
        PLANNER,
        "SCN-1",
        T1,
        name="renamed",
        changes={"remaining_overrides": {"PC-21": 480}},
    )
    assert updated["name"] == "renamed"
    assert updated["changes"] == {"remaining_overrides": {"PC-21": 480}}
    assert updated["updated_by"] == "demo-planner"
    assert updated["updated_at"] == T1

    assert cc.delete_scenario(db, PLANNER, "SCN-1") == {"deleted": "SCN-1"}
    with pytest.raises(cc.NotFound):
        cc.get_scenario(db, "SCN-1")


@pytest.mark.parametrize(
    "changes,fragment",
    [
        ({"due_date_changes": {"PC-23": "2026-12-20"}}, "unknown change kinds"),
        ({"target_date_changes": {"PC-999": "2026-12-20"}}, "no story or milestone"),
        ({"target_date_changes": {"PC-23": "soonish"}}, "ISO date"),
        ({"finish_delays": {"PC-999": {"working_days": 5}}}, "no story"),
        ({"finish_delays": {"PC-23": {"weeks": 1}}}, "working_days"),
        ({"finish_delays": {"PC-23": {"working_days": 0}}}, "integer >= 1"),
        ({"added_effort_minutes": {"PC-23": -480}}, "integer >= 1"),
        ({"added_effort_minutes": {"PC-23": 2.5}}, "integer >= 1"),
        ({"remaining_overrides": {"PC-23": -1}}, "integer >= 0"),
        ({}, "change set is empty"),
    ],
)
def test_invalid_change_sets_rejected(db, changes, fragment):
    with pytest.raises(cc.Invalid) as excinfo:
        cc.create_scenario(db, PLANNER, "bad", changes, T0)
    assert fragment in str(excinfo.value)


# ---------------------------------------------------------------------------
# What-if evaluation (reproducible, revision-stamped, kinds kept distinct)
# ---------------------------------------------------------------------------


def test_whatif_diff_is_reproducible(db):
    first = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    second = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first["as_of_date"] == pf.DEFAULT_REFERENCE_DATE
    assert first["state_revision"] == 1


def test_flagship_small_slip_absorbed_large_slip_propagates(db):
    small = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    assert small["diff"]["items"]["PC-23"]["finish_date"] == {
        "baseline": "2026-12-07",
        "scenario": "2026-12-14",
    }
    assert "PC-24" not in small["diff"]["items"]

    large = cc.evaluate_changes(db, FLAGSHIP_LARGE)
    assert "PC-24" in large["diff"]["items"]


def test_change_kinds_stay_distinct_in_evaluation(db):
    # Target change: comparisons move, the schedule does not.
    target = cc.evaluate_changes(
        db, {"target_date_changes": {"PC-27": "2027-01-15"}}
    )
    pc27 = target["diff"]["items"]["PC-27"]
    assert "due_date" in pc27 and "finish_date" not in pc27

    # Reported finish delay: the forecast moves without invented effort.
    delay = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    assert "finish_date" in delay["diff"]["items"]["PC-23"]

    # Added effort: remaining effort grows and consumes capacity.
    added = cc.evaluate_changes(db, {"added_effort_minutes": {"PC-23": 480}})
    assert added["diff"]["items"]["PC-23"]["finish_date"]["scenario"] > "2026-12-07"


def test_remaining_override_turns_incomplete_into_forecast(db):
    # PC-32 is the deliberately unestimated, unreported story: its baseline
    # forecast is incomplete, and a scenario override is enough to date it.
    outcome = cc.evaluate_changes(db, {"remaining_overrides": {"PC-32": 960}})
    assert outcome["baseline"]["items"]["PC-32"]["completeness"] == "incomplete"
    assert outcome["scenario"]["items"]["PC-32"]["finish_date"] is not None
    assert outcome["scenario"]["items"]["PC-32"]["remaining_source"] == "override"
    assert "completeness" in outcome["diff"]["items"]["PC-32"]


def test_scenario_evaluation_uses_stored_changes(db):
    cc.create_scenario(db, PLANNER, "slip", FLAGSHIP_SMALL, T0)
    ad_hoc = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    stored = cc.evaluate_scenario(db, "SCN-1")
    assert stored["scenario_id"] == "SCN-1"
    assert stored["diff"] == ad_hoc["diff"]


# -- engine-level override semantics (pure scheduler) ------------------------


def _mini_inputs():
    base = {
        "estimate_minutes": 960,
        "remaining_is_assumed": False,
        "remaining_source": None,
        "external_blocker": False,
        "priority": "P1",
        "due_date": None,
        "completed_date": None,
        "finish_not_before": None,
    }
    return {
        "as_of_date": "2026-12-07",  # a Monday
        "work_items": [
            {
                **base,
                "key": "T-0",
                "assignee": "ana",
                "status": "done",
                "remaining_minutes": 0,
                "started": True,
                "completed_date": "2026-12-04",
            },
            {
                **base,
                "key": "T-1",
                "assignee": "ana",
                "status": "in_progress",
                "remaining_minutes": None,
                "started": True,
            },
        ],
        "dependencies": [],
        "capacity": [
            {"assignee": "ana", "date": "2026-12-07", "minutes": 480},
            {"assignee": "ana", "date": "2026-12-08", "minutes": 480},
        ],
        "milestones": [],
    }


def test_engine_override_replaces_unknown_remaining():
    outcome = scheduler.apply_scenario(
        _mini_inputs(), {"remaining_overrides": {"T-1": 480}}
    )
    assert outcome["baseline"]["items"]["T-1"]["finish_date"] is None
    scenario_item = outcome["scenario"]["items"]["T-1"]
    assert scenario_item["finish_date"] == "2026-12-07"
    assert scenario_item["completeness"] == "complete"
    assert scenario_item["remaining_source"] == "override"


def test_engine_override_applies_before_added_effort():
    outcome = scheduler.apply_scenario(
        _mini_inputs(),
        {
            "remaining_overrides": {"T-1": 480},
            "added_effort_minutes": {"T-1": 480},
        },
    )
    # Override sets remaining to 480, added effort tops it up to 960: two
    # 480-minute days. Without the override the addition could not apply.
    assert outcome["scenario"]["items"]["T-1"]["finish_date"] == "2026-12-08"
    assert outcome["diff"]["notes"] == []


def test_engine_override_on_done_work_is_noted_and_ignored():
    outcome = scheduler.apply_scenario(
        _mini_inputs(), {"remaining_overrides": {"T-0": 480}}
    )
    assert outcome["scenario"]["items"]["T-0"]["finish_date"] == "2026-12-04"
    assert outcome["diff"]["notes"] == [
        {
            "code": "remaining_override_on_done",
            "key": "T-0",
            "detail": "done work keeps zero remaining; override ignored",
        }
    ]


# ---------------------------------------------------------------------------
# Proposals: exact change set + source revision binding
# ---------------------------------------------------------------------------


def test_proposal_binds_exact_change_set_and_revision(db):
    cc.create_scenario(db, PLANNER, "all kinds", ALL_KINDS, T0)
    proposal = cc.create_proposal(db, PLANNER, "Apply all kinds", T0, scenario_id="SCN-1")

    assert proposal["id"] == "PRP-1"
    assert proposal["status"] == "open"
    assert proposal["base_revision"] == 1
    assert proposal["changes"] == ALL_KINDS
    assert proposal["impact"]["state_revision"] == 1
    assert proposal["impact"]["as_of_date"] == pf.DEFAULT_REFERENCE_DATE

    by_op = {}
    for mutation in proposal["mutations"]:
        by_op.setdefault(mutation["op"], []).append(mutation)

    # The relative working-day delay is resolved to a concrete date against
    # the baseline forecast the proposal is bound to.
    assert by_op["set_finish_not_before"] == [
        {
            "op": "set_finish_not_before",
            "story_key": "PC-23",
            "from": None,
            "to": "2026-12-14",
        }
    ]
    assert {
        "op": "set_due_date",
        "story_key": "PC-27",
        "from": db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0][
            "due_date"
        ],
        "to": "2027-01-15",
    } in by_op["set_due_date"]
    assert by_op["set_milestone_target"][0]["milestone_id"] == "march-launch"
    assert by_op["set_remaining"] == [
        {
            "op": "set_remaining",
            "story_key": "PC-21",
            "from_minutes": 240,
            "to_minutes": 960,
        }
    ]
    add = by_op["add_effort"][0]
    estimate_days = db.exec(
        "SELECT estimate_days FROM stories WHERE key = 'PC-22'"
    )[0]["estimate_days"]
    assert add["estimate_days_from"] == estimate_days
    assert add["estimate_days_to"] == estimate_days + 1.0
    assert add["remaining_minutes_from"] == 720
    assert add["remaining_minutes_to"] == 1200

    created_events = _events(db, entity_key="PRP-1", event_type="proposal_created")
    assert len(created_events) == 1
    assert created_events[0]["actor_id"] == "demo-planner"


@pytest.mark.parametrize(
    "kwargs,fragment",
    [
        ({"title": " ", "changes": FLAGSHIP_SMALL}, "title required"),
        ({"title": "t"}, "provide scenario_id or changes"),
        (
            {"title": "t", "changes": {"added_effort_minutes": {"PC-32": 480}}},
            "no estimate",
        ),
        (
            {
                "title": "t",
                "changes": {
                    "remaining_overrides": {"PC-23": 480},
                    "added_effort_minutes": {"PC-23": 480},
                },
            },
            "single remaining override",
        ),
        (
            {"title": "t", "changes": {"finish_delays": {"PC-32": {"working_days": 5}}}},
            "no forecast finish",
        ),
    ],
)
def test_unbindable_proposals_rejected(db, kwargs, fragment):
    with pytest.raises(cc.Invalid) as excinfo:
        cc.create_proposal(db, PLANNER, kwargs.pop("title", "t"), T0, **kwargs)
    assert fragment in str(excinfo.value)


# ---------------------------------------------------------------------------
# Apply pipeline: lifecycle, atomic state + audit, idempotency
# ---------------------------------------------------------------------------


def _propose(db, changes, title="change"):
    return cc.create_proposal(db, PLANNER, title, T0, changes=changes)


def test_full_apply_lifecycle_updates_state_and_audit(db):
    proposal = _propose(db, ALL_KINDS)
    begin = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    assert begin == {
        "proposal_id": "PRP-1",
        "apply_id": "APL-1",
        "status": "applying",
        "resumed": False,
    }

    validated = cc.apply_validate(db, "PRP-1", "APL-1", T1)
    assert validated["already_applied"] is False

    snapshot = cc.apply_snapshot(db, "PRP-1", "APL-1", T1)
    assert snapshot["state_revision"] == 1
    assert snapshot["stories"]["PC-27"]["due_date"] != "2027-01-15"
    assert snapshot["remaining_reports"]["PC-21"]["remaining_minutes"] == 240
    assert snapshot["finish_constraints"]["PC-23"] is None
    assert snapshot["milestones"]["march-launch"]["target_date"] != "2027-04-01"

    result = cc.apply_finish(db, "PRP-1", "APL-1", T2)
    assert result["base_revision"] == 1
    assert result["new_revision"] == 2
    assert result["mutations_applied"] == 5
    assert store.get_revision(db) == 2

    # Program state reflects every mutation.
    assert (
        db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0]["due_date"]
        == "2027-01-15"
    )
    assert (
        db.exec("SELECT target_date FROM milestones WHERE id = 'march-launch'")[0][
            "target_date"
        ]
        == "2027-04-01"
    )
    constraint = db.exec(
        "SELECT * FROM finish_constraints WHERE story_key = 'PC-23'"
    )[0]
    assert constraint["not_before"] == "2026-12-14"
    assert constraint["reported_by"] == "demo-approver"
    pc21 = db.exec(
        "SELECT * FROM remaining_reports WHERE story_key = 'PC-21'"
    )[0]
    assert pc21["remaining_minutes"] == 960
    assert pc21["reported_on"] == T2[:10]
    assert (
        db.exec("SELECT remaining_minutes FROM remaining_reports WHERE story_key = 'PC-22'")[
            0
        ]["remaining_minutes"]
        == 1200
    )

    # The adapter feeds the applied facts straight back into the engine.
    inputs = adapter.engine_inputs_from_db(db, pf.DEFAULT_REFERENCE_DATE)
    pc23 = next(i for i in inputs["work_items"] if i["key"] == "PC-23")
    assert pc23["finish_not_before"] == "2026-12-14"
    pc21_item = next(i for i in inputs["work_items"] if i["key"] == "PC-21")
    assert pc21_item["remaining_minutes"] == 960

    # Audit trail: one event per mutation plus the proposal event, same actor.
    assert [e["event_type"] for e in _events(db, entity_key="PRP-1")] == [
        "proposal_applied",
        "proposal_created",
    ]
    for entity, event_type, old, new in [
        ("PC-27", "due_date_changed", None, "2027-01-15"),
        ("march-launch", "target_date_changed", None, "2027-04-01"),
        ("PC-23", "finish_constraint_changed", None, "2026-12-14"),
        ("PC-21", "remaining_effort_changed", "240", "960"),
        ("PC-22", "estimate_changed", None, None),
    ]:
        events = [
            e
            for e in _events(db, entity_key=entity, event_type=event_type)
            if e["occurred_at"] == T2
        ]
        assert len(events) == 1, (entity, event_type)
        assert events[0]["actor_id"] == "demo-approver"
        if new is not None:
            assert events[0]["new_value"] == new

    final = cc.get_proposal(db, "PRP-1")
    assert final["status"] == "applied"
    assert final["applied_at"] == T2
    assert final["decided_by"] == "demo-approver"
    assert final["apply_result"] == result


def test_demo_rescope_apply_flips_compliance_audit_on_the_board(db):
    # README walkthrough end to end (RC1-736): propose the PC-39 re-scope,
    # approve and apply, and the board's Compliance Audit forecast goes from
    # six days late to two days early.
    def audit_card():
        return next(
            m for m in board.board_view(db)["milestones"] if m["id"] == "compliance-audit"
        )

    assert audit_card()["slip_days"] == 6
    proposal = _propose(db, {"remaining_overrides": {"PC-39": 480}}, "PC-39 re-scoped")
    begin = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    _run_pipeline(db, proposal["id"], begin["apply_id"], T2)
    card = audit_card()
    assert card["completeness"] != scheduler.INCOMPLETE
    assert card["projected_finish"] == "2027-01-12"
    assert card["slip_days"] == -2


def test_apply_finish_is_idempotent_per_apply_id(db):
    proposal = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}})
    cc.begin_apply(db, APPROVER, proposal["id"], T1)
    first = cc.apply_finish(db, proposal["id"], "APL-1", T2)
    events_before = len(_events(db))
    # A Workflow retry re-executes the apply step with the same apply_id.
    second = cc.apply_finish(db, proposal["id"], "APL-1", "2026-12-01T15:00:00Z")
    assert second == first
    assert store.get_revision(db) == 2
    assert len(_events(db)) == events_before


def test_duplicate_application_rejected(db):
    proposal = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}})
    cc.begin_apply(db, APPROVER, proposal["id"], T1)
    cc.apply_finish(db, proposal["id"], "APL-1", T2)

    with pytest.raises(cc.Conflict) as excinfo:
        cc.begin_apply(db, APPROVER, proposal["id"], T2)
    assert "only open proposals" in str(excinfo.value)

    with pytest.raises(cc.Conflict) as excinfo:
        cc.apply_finish(db, proposal["id"], "APL-2", T2)
    assert "different apply attempt" in str(excinfo.value)


def test_begin_apply_resumes_instead_of_minting_second_attempt(db):
    proposal = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}})
    first = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    second = cc.begin_apply(db, APPROVER, proposal["id"], T2)
    assert second["apply_id"] == first["apply_id"]
    assert second["resumed"] is True


def _run_pipeline(db, proposal_id, apply_id, now):
    """The ApplyChangesWorkflow step sequence, as the Durable Object sees it."""
    validated = cc.apply_validate(db, proposal_id, apply_id, now)
    if validated.get("already_applied"):
        return {"already_applied": True}
    cc.apply_snapshot(db, proposal_id, apply_id, now)
    return cc.apply_finish(db, proposal_id, apply_id, now)


def test_workflow_retries_cannot_double_apply(db):
    proposal = _propose(db, {"added_effort_minutes": {"PC-23": 480}})
    begin = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    apply_id = begin["apply_id"]

    # Crash after the snapshot step: the engine re-runs the instance from the
    # top (completed steps replay against the same DO state).
    cc.apply_validate(db, proposal["id"], apply_id, T1)
    cc.apply_snapshot(db, proposal["id"], apply_id, T1)
    first = _run_pipeline(db, proposal["id"], apply_id, T2)
    assert first["new_revision"] == 2

    # Crash after the apply step succeeded but before its result was
    # recorded by the engine: the step re-executes and must be a no-op.
    events_before = len(_events(db))
    estimate = db.exec("SELECT estimate_days FROM stories WHERE key = 'PC-23'")[0][
        "estimate_days"
    ]
    retried = _run_pipeline(db, proposal["id"], apply_id, "2026-12-01T15:00:00Z")
    assert retried == {"already_applied": True}
    assert store.get_revision(db) == 2
    assert len(_events(db)) == events_before
    assert (
        db.exec("SELECT estimate_days FROM stories WHERE key = 'PC-23'")[0][
            "estimate_days"
        ]
        == estimate
    )


def test_failure_mid_apply_rolls_back_everything_then_retry_applies_once(
    db, monkeypatch
):
    # Atomicity, not just detection: a write failure after the first
    # mutation must leave no partial change at all - no mutated rows, no
    # history events, no revision bump, no status flip - and a retry of the
    # same apply_id must then apply exactly once.
    proposal = _propose(
        db,
        {
            "target_date_changes": {"PC-27": "2027-01-15"},
            "remaining_overrides": {"PC-21": 960},
        },
    )
    begin = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    due_before = db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0][
        "due_date"
    ]
    events_before = len(_events(db))

    real_apply_mutation = cc._apply_mutation
    calls = {"n": 0}

    def flaky(db_, mutation, actor_id, now):
        calls["n"] += 1
        if calls["n"] == 2:  # first write already executed, then the crash
            raise RuntimeError("injected write failure")
        real_apply_mutation(db_, mutation, actor_id, now)

    monkeypatch.setattr(cc, "_apply_mutation", flaky)
    with pytest.raises(RuntimeError, match="injected write failure"):
        cc.apply_finish(db, proposal["id"], begin["apply_id"], T2)

    # Everything rolled back: the first mutation's writes included.
    assert (
        db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0]["due_date"]
        == due_before
    )
    assert (
        db.exec(
            "SELECT remaining_minutes FROM remaining_reports WHERE story_key = 'PC-21'"
        )[0]["remaining_minutes"]
        == 240
    )
    assert store.get_revision(db) == 1
    assert len(_events(db)) == events_before
    assert cc.get_proposal(db, proposal["id"])["status"] == "applying"

    # The retry (calls 3 and 4 pass) applies exactly once.
    result = cc.apply_finish(db, proposal["id"], begin["apply_id"], T2)
    assert result["new_revision"] == 2
    assert calls["n"] == 4
    assert (
        db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0]["due_date"]
        == "2027-01-15"
    )
    assert (
        db.exec(
            "SELECT remaining_minutes FROM remaining_reports WHERE story_key = 'PC-21'"
        )[0]["remaining_minutes"]
        == 960
    )
    assert store.get_revision(db) == 2
    applied_events = _events(db, entity_key=proposal["id"], event_type="proposal_applied")
    assert len(applied_events) == 1
    # And a further retry is the idempotent no-op, not a second application.
    assert cc.apply_finish(db, proposal["id"], begin["apply_id"], T2) == result
    assert store.get_revision(db) == 2


def test_transaction_rollback_in_test_adapter_twin(db):
    # The sqlite3 twin honors the same contract the DO adapter maps onto
    # storage.transactionSync: writes inside a failed transaction vanish,
    # and the typed exception propagates unchanged.
    class Boom(Exception):
        pass

    def write_then_fail():
        db.exec(
            "UPDATE stories SET due_date = '2099-01-01' WHERE key = 'PC-27'"
        )
        raise Boom()

    with pytest.raises(Boom):
        db.transaction(write_then_fail)
    assert (
        db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0]["due_date"]
        != "2099-01-01"
    )


def test_stale_proposal_rejected_after_another_apply(db):
    first = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}}, "first")
    second = _propose(db, {"target_date_changes": {"PC-27": "2027-02-01"}}, "second")
    assert second["base_revision"] == 1

    cc.begin_apply(db, APPROVER, first["id"], T1)
    cc.apply_finish(db, first["id"], "APL-1", T1)

    with pytest.raises(cc.Conflict) as excinfo:
        cc.begin_apply(db, APPROVER, second["id"], T2)
    assert excinfo.value.extra["base_revision"] == 1
    assert excinfo.value.extra["current_revision"] == 2

    stale = cc.get_proposal(db, second["id"])
    assert stale["status"] == "stale"
    assert "no longer current" in stale["decision_note"]
    assert _events(db, entity_key=second["id"], event_type="proposal_stale")


def test_concurrent_approvals_race_is_decided_atomically(db):
    # Two proposals approved at the same revision: whichever apply step runs
    # first wins; the loser is marked stale inside the same atomic check the
    # winner used, never half-applied.
    first = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}}, "first")
    second = _propose(db, {"remaining_overrides": {"PC-21": 960}}, "second")
    begin_first = cc.begin_apply(db, APPROVER, first["id"], T1)
    begin_second = cc.begin_apply(db, APPROVER, second["id"], T1)

    cc.apply_finish(db, first["id"], begin_first["apply_id"], T1)
    with pytest.raises(cc.Conflict):
        cc.apply_finish(db, second["id"], begin_second["apply_id"], T2)

    assert cc.get_proposal(db, second["id"])["status"] == "stale"
    # The loser wrote nothing: PC-21's owner report is untouched.
    assert (
        db.exec("SELECT remaining_minutes FROM remaining_reports WHERE story_key = 'PC-21'")[
            0
        ]["remaining_minutes"]
        == 240
    )


def test_edit_bypassing_revision_counter_still_caught(db):
    # Defense in depth: the recorded old values are re-checked even when the
    # revision counter never moved.
    proposal = _propose(db, {"target_date_changes": {"PC-27": "2027-01-15"}})
    cc.begin_apply(db, APPROVER, proposal["id"], T1)
    db.exec("UPDATE stories SET due_date = '2026-12-24' WHERE key = 'PC-27'")

    with pytest.raises(cc.Conflict) as excinfo:
        cc.apply_finish(db, proposal["id"], "APL-1", T2)
    assert excinfo.value.extra["mismatches"][0]["field"] == "due_date"
    assert cc.get_proposal(db, proposal["id"])["status"] == "stale"
    assert db.exec("SELECT due_date FROM stories WHERE key = 'PC-27'")[0][
        "due_date"
    ] == "2026-12-24"  # nothing was applied


def test_reject_lifecycle(db):
    proposal = _propose(db, FLAGSHIP_SMALL)
    rejected = cc.reject_proposal(
        db, APPROVER, proposal["id"], T1, note="capacity dispute"
    )
    assert rejected["status"] == "rejected"
    assert rejected["decided_by"] == "demo-approver"
    assert rejected["decision_note"] == "capacity dispute"
    events = _events(db, entity_key=proposal["id"], event_type="proposal_rejected")
    assert events and events[0]["new_value"] == "capacity dispute"

    with pytest.raises(cc.Conflict):
        cc.begin_apply(db, APPROVER, proposal["id"], T2)
    with pytest.raises(cc.Conflict):
        cc.reject_proposal(db, APPROVER, proposal["id"], T2)


def test_applied_proposal_changes_the_next_whatif_baseline(db):
    # Reproducibility is revision-scoped: applying a change moves the
    # revision, and evaluations against the new state say so.
    before = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    proposal = _propose(db, {"remaining_overrides": {"PC-23": 2400}})
    cc.begin_apply(db, APPROVER, proposal["id"], T1)
    cc.apply_finish(db, proposal["id"], "APL-1", T1)

    after = cc.evaluate_changes(db, FLAGSHIP_SMALL)
    assert after["state_revision"] == 2
    assert (
        after["baseline"]["items"]["PC-23"]["finish_date"]
        != before["baseline"]["items"]["PC-23"]["finish_date"]
    )


# ---------------------------------------------------------------------------
# Permission matrix (enforced by the operations themselves)
# ---------------------------------------------------------------------------

ACTORS = {"anonymous": None, "viewer": VIEWER, "planner": PLANNER, "approver": APPROVER}
RANK = {"anonymous": -1, "viewer": 0, "planner": 1, "approver": 2}


@pytest.mark.parametrize("operation,required", sorted(cc.REQUIRED_ROLES.items()))
@pytest.mark.parametrize("actor_name", sorted(ACTORS))
def test_required_roles_matrix(operation, required, actor_name):
    actor = ACTORS[actor_name]
    allowed = RANK[actor_name] >= auth.ROLE_RANK[required]
    if allowed:
        assert cc.require_role(actor, operation) is actor
    else:
        with pytest.raises(cc.Forbidden) as excinfo:
            cc.require_role(actor, operation)
        assert excinfo.value.extra["required_role"] == required


MUTATING_CALLS = {
    "scenario_create": lambda db, actor: cc.create_scenario(
        db, actor, "s", FLAGSHIP_SMALL, T0
    ),
    "scenario_update": lambda db, actor: cc.update_scenario(
        db, actor, "SCN-99", T0, name="n"
    ),
    "scenario_delete": lambda db, actor: cc.delete_scenario(db, actor, "SCN-99"),
    "proposal_create": lambda db, actor: cc.create_proposal(
        db, actor, "p", T0, changes=FLAGSHIP_SMALL
    ),
    "proposal_reject": lambda db, actor: cc.reject_proposal(db, actor, "PRP-99", T0),
    "proposal_apply": lambda db, actor: cc.begin_apply(db, actor, "PRP-99", T0),
}


@pytest.mark.parametrize("operation", sorted(MUTATING_CALLS))
def test_viewer_mutation_attempts_forbidden(db, operation):
    # The role check runs before any lookup or write: a viewer gets 403 even
    # for targets that do not exist, and state is untouched.
    with pytest.raises(cc.Forbidden) as excinfo:
        MUTATING_CALLS[operation](db, VIEWER)
    assert excinfo.value.status == 403
    assert cc.list_scenarios(db) == [] and cc.list_proposals(db) == []


def test_planner_cannot_apply_or_reject(db):
    proposal = _propose(db, FLAGSHIP_SMALL)
    with pytest.raises(cc.Forbidden):
        cc.begin_apply(db, PLANNER, proposal["id"], T1)
    with pytest.raises(cc.Forbidden):
        cc.reject_proposal(db, PLANNER, proposal["id"], T1)
    assert cc.get_proposal(db, proposal["id"])["status"] == "open"


def test_deleting_scenario_referenced_by_proposal_is_fk_safe(db):
    # Caught live: the DO's SQLite enforces the proposals.scenario_id
    # foreign key, so deletion must clear the pointer first. The proposal
    # keeps its own copy of the change set.
    cc.create_scenario(db, PLANNER, "draft", FLAGSHIP_SMALL, T0)
    proposal = cc.create_proposal(db, PLANNER, "from draft", T0, scenario_id="SCN-1")
    cc.delete_scenario(db, PLANNER, "SCN-1")
    survivor = cc.get_proposal(db, proposal["id"])
    assert survivor["scenario_id"] is None
    assert survivor["changes"] == FLAGSHIP_SMALL


def test_pre_rc1_707_remaining_reports_table_is_rebuilt(fx, report):
    # Caught live: the pre-RC1-707 table constrained reported_by to
    # team(id), which the DO's SQLite enforces, rejecting applied proposals
    # that record an app user as the reporter. ensure_schema rebuilds it.
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    database.exec(
        "CREATE TABLE team (id TEXT PRIMARY KEY, name TEXT NOT NULL,"
        " role TEXT NOT NULL)"
    )
    database.exec(
        "CREATE TABLE remaining_reports ("
        " story_key TEXT PRIMARY KEY,"
        " remaining_minutes INTEGER NOT NULL,"
        " reported_by TEXT NOT NULL REFERENCES team(id),"
        " reported_on TEXT NOT NULL)"
    )
    fixture_sinks.StoreSink(database).write(fx, remaining_report=report)
    assert len(store.remaining_reports(database)) == len(report["reports"])

    proposal = cc.create_proposal(
        database, PLANNER, "report", T0, changes={"remaining_overrides": {"PC-21": 960}}
    )
    cc.begin_apply(database, APPROVER, proposal["id"], T1)
    cc.apply_finish(database, proposal["id"], "APL-1", T2)
    row = database.exec(
        "SELECT reported_by FROM remaining_reports WHERE story_key = 'PC-21'"
    )[0]
    assert row["reported_by"] == "demo-approver"


def test_approver_inherits_planner_and_viewer_abilities(db):
    scenario = cc.create_scenario(db, APPROVER, "mine", FLAGSHIP_SMALL, T0)
    assert scenario["created_by"] == "demo-approver"
    proposal = cc.create_proposal(
        db, APPROVER, "self-serve", T0, scenario_id=scenario["id"]
    )
    assert proposal["created_by"] == "demo-approver"
