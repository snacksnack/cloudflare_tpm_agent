"""Adapter tests (RC1-706): the documented day -> minute conversion from the
RC1-705 store, integer capacity distribution, remaining-effort defaults, and
an end-to-end run of the engine over the real deterministic fixtures."""

import json
import sqlite3

import pytest

import fixture_sinks
import program_fixtures as pf
import schedule_adapter as adapter
import scheduler


class Sqlite3Adapter:
    """Test twin of the Durable Object's SQL adapter (as in test_store.py)."""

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


@pytest.fixture(scope="module")
def fx():
    return pf.generate_program()


@pytest.fixture(scope="module")
def db(fx):
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(database).write(fx)
    return database


@pytest.fixture(scope="module")
def inputs(db):
    return adapter.engine_inputs_from_db(db, pf.DEFAULT_REFERENCE_DATE)


def _item(inputs, key):
    return next(i for i in inputs["work_items"] if i["key"] == key)


# -- conversion -------------------------------------------------------------


def test_minutes_from_days_conversion():
    assert adapter.minutes_from_days(5) == 2400
    assert adapter.minutes_from_days(0.5) == 240
    assert adapter.minutes_from_days(None) is None
    assert isinstance(adapter.minutes_from_days(3), int)


def test_capacity_distribution_is_even_with_stable_remainder():
    # 2026-12-07..2026-12-15 has 7 weekdays; one effort-day = 480 minutes:
    # 480 = 7 * 68 + 4, so the earliest four weekdays get the extra minute.
    spread = adapter.distribute_sprint_capacity("2026-12-07", "2026-12-15", 1)
    assert sum(spread.values()) == 480
    assert all(isinstance(v, int) for v in spread.values())
    days = sorted(spread)
    assert [spread[d] for d in days] == [69, 69, 69, 69, 68, 68, 68]


def test_capacity_distribution_weekend_only_window():
    assert adapter.distribute_sprint_capacity("2026-12-12", "2026-12-13", 1) == {}


def test_fixture_capacity_expands_to_weekdays(inputs, fx):
    # Every fixture sprint window holds exactly 10 weekdays.
    assert len(inputs["capacity"]) == len(fx["sprints"]) * len(fx["team"]) * 10
    # Jonah (SRE) has 6 capacity-days per sprint: 2880 minutes over 10 days.
    sprint = fx["sprints"][0]
    jonah_days = [
        row
        for row in inputs["capacity"]
        if row["assignee"] == "jonah"
        and sprint["starts_on"] <= row["date"] <= sprint["ends_on"]
    ]
    assert len(jonah_days) == 10
    assert all(row["minutes"] == 288 for row in jonah_days)


# -- remaining-effort defaults ----------------------------------------------


def test_status_based_remaining_defaults(inputs):
    done = _item(inputs, "PC-10")
    assert done["remaining_minutes"] == 0
    assert done["completed_date"] is not None

    backlog = _item(inputs, "PC-37")  # 3 estimate-days
    assert backlog["estimate_minutes"] == 1440
    assert backlog["remaining_minutes"] == 1440
    assert backlog["remaining_is_assumed"] is True

    unestimated_backlog = _item(inputs, "PC-33")
    assert unestimated_backlog["remaining_minutes"] is None
    assert unestimated_backlog["remaining_is_assumed"] is False

    in_progress = _item(inputs, "PC-23")  # explicit remaining required
    assert in_progress["estimate_minutes"] == 2400
    assert in_progress["remaining_minutes"] is None
    assert in_progress["started"] is True


def test_blocked_story_with_known_dependency_is_not_external(inputs):
    blocked = _item(inputs, "PC-28")  # waits on PC-26, which is in progress
    assert blocked["status"] == "blocked"
    assert blocked["external_blocker"] is False


def test_remaining_override_wins_over_defaults(db):
    overrides = {"PC-23": 480, "PC-37": 960}
    inputs = adapter.engine_inputs_from_db(
        db, pf.DEFAULT_REFERENCE_DATE, remaining_overrides=overrides
    )
    assert _item(inputs, "PC-23")["remaining_minutes"] == 480
    patched = _item(inputs, "PC-37")
    # The override is explicit: not an assumption, and the (unchanged)
    # estimate does not overwrite it.
    assert patched["remaining_minutes"] == 960
    assert patched["remaining_is_assumed"] is False
    assert patched["estimate_minutes"] == 1440


# -- end to end over the real fixtures --------------------------------------


def test_adapter_and_engine_are_deterministic(db):
    first = adapter.engine_inputs_from_db(db, pf.DEFAULT_REFERENCE_DATE)
    second = adapter.engine_inputs_from_db(db, pf.DEFAULT_REFERENCE_DATE)
    assert first == second
    a = scheduler.schedule_program(first)
    b = scheduler.schedule_program(second)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_full_fixture_forecast_shape(inputs):
    result = scheduler.schedule_program(inputs)
    assert result["cycles"] == []
    assert len(result["items"]) == 33

    # In-progress fixtures carry no explicit remaining effort, so their
    # forecasts are honestly incomplete rather than silently guessed.
    pc23 = result["items"]["PC-23"]
    assert pc23["finish_date"] is None
    assert "missing_remaining_effort" in pc23["reasons"]

    # The seeded overdue story is flagged against its target date.
    assert result["items"]["PC-27"]["overdue_at_as_of"] is True

    # A backlog story with an estimated owner schedules as assumption-based.
    pc37 = result["items"]["PC-37"]
    assert pc37["finish_date"] is not None
    assert pc37["completeness"] == "assumption_dependent"
    assert "remaining_defaulted_to_estimate" in pc37["assumptions"]

    # March Launch gates epics with unknown work: incomplete, with only a
    # labeled lower bound exposed.
    launch = result["milestones"]["march-launch"]
    assert launch["completeness"] == "incomplete"
    assert launch["projected_finish"] is None
    assert launch["known_work_finish"] is not None
    assert launch["known_work_is_lower_bound"] is True
    reason_codes = {r["code"] for r in launch["reasons"]}
    assert "missing_remaining_effort" in reason_codes


def test_overrides_turn_unknowns_into_forecasts(db):
    inputs = adapter.engine_inputs_from_db(
        db, pf.DEFAULT_REFERENCE_DATE, remaining_overrides={"PC-23": 480}
    )
    result = scheduler.schedule_program(inputs)
    pc23 = result["items"]["PC-23"]
    assert pc23["finish_date"] is not None
    # Marcus still has other unknown-remaining work, so the date is
    # assumption-dependent, not falsely confident.
    assert pc23["completeness"] == "assumption_dependent"
    assert "unknown_competing_work" in pc23["assumptions"]
