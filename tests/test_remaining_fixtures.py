"""Owner-reported remaining-effort fixtures (RC1-706): deterministic
generation with its own golden digest, seeding into the remaining_reports
table, adapter precedence and provenance, and the end-to-end what-if the
reports exist to enable - all without touching the RC1-705 program fixture
or its digest."""

import sqlite3
from datetime import date

import pytest

import fixture_sinks
import program_fixtures as pf
import program_store as store
import remaining_fixtures as rf
import schedule_adapter as adapter
import scheduler

GOLDEN_REPORT_DIGEST = (
    "86833068207243daabbcb4ccfbb0e5c8d31fd51c63090aa600b28dd12fb050bf"
)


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
def report():
    return rf.generate_remaining_report()


@pytest.fixture(scope="module")
def db(fx, report):
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(database).write(fx, remaining_report=report)
    return database


@pytest.fixture(scope="module")
def inputs(db):
    return adapter.engine_inputs_from_db(db, pf.DEFAULT_REFERENCE_DATE)


# -- generation -------------------------------------------------------------


def test_report_is_deterministic_with_golden_digest(report):
    assert rf.generate_remaining_report() == report
    assert rf.report_digest(report) == GOLDEN_REPORT_DIGEST


def test_program_fixture_digest_is_untouched(fx):
    # The supplemental report must not perturb the RC1-705 golden artifact.
    assert pf.fixture_digest(fx) == pf.fixture_digest(pf.generate_program())


def test_reports_cover_active_stories_and_leave_seeded_unknowns(fx, report):
    stories = {s["key"]: s for s in fx["stories"]}
    active = {
        k for k, s in stories.items() if s["status"] not in ("backlog", "done")
    }
    reported = {r["story_key"] for r in report["reports"]}
    assert reported <= active
    # The two deliberate unknowns stay unreported: the stale story and the
    # unestimated story, so C9 risk surfacing keeps real findings.
    assert set(rf.UNREPORTED_KEYS) == active - reported
    for row in report["reports"]:
        assert isinstance(row["remaining_minutes"], int)
        assert row["reported_by"] == stories[row["story_key"]]["assignee"]
        reported_on = row["reported_on"]
        assert reported_on < pf.DEFAULT_REFERENCE_DATE
        assert date.fromisoformat(reported_on).weekday() < 5


# -- storage ----------------------------------------------------------------


def test_seed_persists_reports_and_digest(db, report):
    rows = store.remaining_reports(db)
    assert len(rows) == len(report["reports"])
    assert rows[0]["story_key"] == "PC-15"
    meta = store.get_meta(db)
    assert meta["remaining_report_digest"] == GOLDEN_REPORT_DIGEST
    assert meta["fixture_digest"]  # program digest still present


def test_reseeding_is_idempotent(db, fx, report):
    before = store.stats(db)["counts"]
    fixture_sinks.StoreSink(db).write(fx, remaining_report=report)
    assert store.stats(db)["counts"] == before


def test_plain_seed_without_report_leaves_table_empty(fx):
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(database).write(fx)
    assert store.remaining_reports(database) == []


# -- adapter precedence and provenance --------------------------------------


def _item(inputs, key):
    return next(i for i in inputs["work_items"] if i["key"] == key)


def test_adapter_merges_reports_with_provenance(inputs):
    reported = _item(inputs, "PC-23")
    assert reported["remaining_minutes"] == 1440
    assert reported["remaining_source"] == "owner_report"
    assert reported["remaining_is_assumed"] is False

    assert _item(inputs, "PC-10")["remaining_source"] == "done"
    assert _item(inputs, "PC-37")["remaining_source"] == "estimate_default"
    for key in rf.UNREPORTED_KEYS:
        unknown = _item(inputs, key)
        assert unknown["remaining_minutes"] is None
        assert unknown["remaining_source"] is None


def test_override_argument_beats_owner_report(db):
    inputs = adapter.engine_inputs_from_db(
        db, pf.DEFAULT_REFERENCE_DATE, remaining_overrides={"PC-23": 480}
    )
    overridden = _item(inputs, "PC-23")
    assert overridden["remaining_minutes"] == 480
    assert overridden["remaining_source"] == "override"


# -- end to end: the forecasts the reports unlock ---------------------------


def test_reported_stories_forecast_and_unknowns_stay_honest(inputs):
    result = scheduler.schedule_program(inputs)
    # Marcus reported everything he holds: his flagship story forecasts
    # with no assumptions at all.
    pc23 = result["items"]["PC-23"]
    assert pc23["finish_date"] == "2026-12-07"
    assert pc23["completeness"] == "complete"
    assert pc23["remaining_source"] == "owner_report"
    assert "marcus" not in result["unknown_work_by_assignee"]
    # The deliberate unknowns still surface as risk, and keep March Launch
    # an explicitly labeled lower bound.
    for key in rf.UNREPORTED_KEYS:
        assert result["items"][key]["completeness"] == "incomplete"
        assert "missing_remaining_effort" in result["items"][key]["reasons"]
    march = result["milestones"]["march-launch"]
    assert march["completeness"] == "incomplete"
    assert march["projected_finish"] is None
    assert march["known_work_is_lower_bound"] is True


def test_stock_milestones_show_three_distinct_states(inputs):
    # The demo board: one milestone on track, one late, one unknown - and
    # the unknown one is unknown only because of March's deliberate gaps.
    ms = scheduler.schedule_program(inputs)["milestones"]
    telemetry, audit, march = ms["telemetry-ga"], ms["compliance-audit"], ms["march-launch"]
    assert telemetry["completeness"] != "incomplete" and telemetry["slip_days"] <= 0
    assert audit["completeness"] != "incomplete" and audit["slip_days"] > 0
    assert march["completeness"] == "incomplete"
    assert march["known_work_finish"] < march["target_date"]  # unknown, not late
    gaps = {k for reason in march["reasons"] for k in reason["story_keys"]}
    assert gaps == {"PC-32", "PC-33", "PC-34", "PC-35", "PC-36"}


def test_what_if_small_slip_is_absorbed_by_capacity(inputs):
    # "If PC-23 slips a week, what moves?" - nothing downstream: Marcus's
    # other started work was the binding constraint, and the diff proves it.
    outcome = scheduler.apply_scenario(
        inputs, {"finish_delays": {"PC-23": {"working_days": 5}}}
    )
    assert outcome["diff"]["items"]["PC-23"]["finish_date"] == {
        "baseline": "2026-12-07",
        "scenario": "2026-12-14",
    }
    assert "PC-24" not in outcome["diff"]["items"]


def test_what_if_large_slip_propagates_downstream(inputs):
    outcome = scheduler.apply_scenario(
        inputs, {"finish_delays": {"PC-23": {"working_days": 10}}}
    )
    pc24 = outcome["diff"]["items"]["PC-24"]
    assert pc24["finish_date"] == {
        "baseline": "2026-12-21",
        "scenario": "2026-12-25",
    }
    assert pc24["start_date"]["scenario"] == "2026-12-22"
