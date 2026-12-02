"""Program board read model (RC1-710), run against stdlib sqlite3 through
the same adapter protocol and SQL the Durable Object uses.

Covers: payload shape, forecast merge (incomplete and assumption-dependent
stories keep their honesty markers), dependency indicators, critical-path
membership, milestone forecasts with lower-bound labeling, determinism, the
not-seeded conflict, and the RC1-710 exit criterion that an applied proposal
is visible on the board (new dates, bumped revision) and in history.
"""

import sqlite3

import pytest

import board
import change_control as cc
import fixture_sinks
import program_fixtures as pf
import program_store as store
import remaining_fixtures as rf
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


PLANNER = {"id": "demo-planner", "role": "planner", "name": "Demo Planner"}
APPROVER = {"id": "demo-approver", "role": "approver", "name": "Demo Approver"}

T0 = "2026-12-01T12:00:00Z"
T1 = "2026-12-01T13:00:00Z"


@pytest.fixture(scope="module")
def fx():
    return pf.generate_program()


@pytest.fixture(scope="module")
def report():
    return rf.generate_remaining_report()


@pytest.fixture()
def db(fx, report):
    adapter = Sqlite3Adapter(sqlite3.connect(":memory:"))
    store.ensure_schema(adapter)
    fixture_sinks.StoreSink(adapter).write(fx, remaining_report=report)
    return adapter


def test_unseeded_board_conflicts():
    adapter = Sqlite3Adapter(sqlite3.connect(":memory:"))
    store.ensure_schema(adapter)
    with pytest.raises(cc.Conflict):
        board.board_view(adapter)


def test_board_shape_covers_every_story_and_epic(db, fx):
    view = board.board_view(db)
    assert view["as_of_date"] == fx["meta"]["reference_date"]
    assert view["state_revision"] == 1

    epic_keys = [epic["key"] for epic in view["epics"]]
    assert epic_keys == sorted(e["key"] for e in fx["epics"])
    stories = [s for epic in view["epics"] for s in epic["stories"]]
    assert sorted(s["key"] for s in stories) == sorted(
        s["key"] for s in fx["stories"]
    )
    for story in stories:
        forecast = story["forecast"]
        assert forecast["completeness"] in (
            scheduler.COMPLETE,
            scheduler.ASSUMPTION_DEPENDENT,
            scheduler.INCOMPLETE,
            None,
        )
        assert isinstance(forecast["reasons"], list)
        assert isinstance(forecast["assumptions"], list)
    for epic in view["epics"]:
        rollup = epic["rollup"]
        assert rollup["stories_total"] == len(epic["stories"])
        assert sum(rollup["status_counts"].values()) == rollup["stories_total"]


def test_incomplete_data_is_surfaced_not_hidden(db):
    """The seeded imperfections (unestimated story, unreported remaining)
    must reach the board as incomplete forecasts with reason codes."""
    view = board.board_view(db)
    stories = [s for epic in view["epics"] for s in epic["stories"]]
    incomplete = [
        s
        for s in stories
        if s["status"] != "done"
        and s["forecast"]["completeness"] == scheduler.INCOMPLETE
    ]
    assert incomplete, "fixtures seed incomplete stories; the board must show them"
    assert all(s["forecast"]["reasons"] for s in incomplete)
    assert any(
        scheduler.R_MISSING_REMAINING in s["forecast"]["reasons"]
        for s in incomplete
    )
    # Epic rollups count them.
    assert sum(e["rollup"]["incomplete_forecasts"] for e in view["epics"]) >= len(
        incomplete
    )
    # Assumption-dependent forecasts carry their assumption codes.
    assumed = [
        s
        for s in stories
        if s["forecast"]["completeness"] == scheduler.ASSUMPTION_DEPENDENT
    ]
    assert assumed and all(s["forecast"]["assumptions"] for s in assumed)


def test_dependency_indicators_match_edges(db, fx):
    view = board.board_view(db)
    stories = {
        s["key"]: s for epic in view["epics"] for s in epic["stories"]
    }
    for edge in fx["dependencies"]:
        assert edge["blocker_key"] in stories[edge["blocked_key"]]["blockers"]
        assert edge["blocked_key"] in stories[edge["blocker_key"]]["dependents"]
    for story in stories.values():
        assert set(story["unresolved_blockers"]) <= set(story["blockers"])
        for blocker in story["unresolved_blockers"]:
            assert stories[blocker]["status"] != "done"


def test_critical_path_membership_is_consistent(db):
    view = board.board_view(db)
    stories = {
        s["key"]: s for epic in view["epics"] for s in epic["stories"]
    }
    critical = set(view["critical_path"]["critical_keys"])
    assert critical, "the seeded program has a critical path"
    flagged = {
        key for key, s in stories.items() if s["forecast"]["on_critical_path"]
    }
    assert flagged == critical
    assert view["critical_path"]["note"]
    assert scheduler.A_DEPENDENCY_ONLY_DURATION in view["critical_path"]["assumptions"]


def test_milestones_carry_forecasts_with_lower_bound_labeling(db, fx):
    view = board.board_view(db)
    assert sorted(m["id"] for m in view["milestones"]) == sorted(
        m["id"] for m in fx["milestones"]
    )
    for milestone in view["milestones"]:
        assert milestone["name"]
        assert milestone["epic_keys"]
        if milestone["completeness"] == scheduler.INCOMPLETE:
            # No full forecast; a known-work date only as a labeled lower bound.
            assert milestone["projected_finish"] is None
            if milestone["known_work_finish"] is not None:
                assert milestone["known_work_is_lower_bound"] is True
    # The seeded imperfections leave at least one milestone without a full
    # forecast, so the "incomplete data" rendering path is exercised.
    assert any(
        m["completeness"] == scheduler.INCOMPLETE for m in view["milestones"]
    )


def test_board_view_is_deterministic(db):
    assert board.board_view(db) == board.board_view(db)


def test_proposal_impact_stores_critical_path_membership(db):
    proposal = cc.create_proposal(
        db,
        PLANNER,
        "Slip PC-23",
        T0,
        changes={"finish_delays": {"PC-23": {"working_days": 10}}},
    )
    cp = proposal["impact"]["critical_path"]
    view = board.board_view(db)
    assert cp["baseline"] == view["critical_path"]["critical_keys"]
    assert isinstance(cp["scenario"], list)


def test_applied_proposal_is_visible_on_board_and_in_history(db):
    """RC1-710 exit criterion, server side: after approve + apply, the board
    shows the new date at a bumped revision and history records the apply."""
    before = board.board_view(db)
    story_key = "PC-27"
    new_due = "2027-01-15"
    stories_before = {
        s["key"]: s for epic in before["epics"] for s in epic["stories"]
    }
    assert stories_before[story_key]["due_date"] != new_due

    proposal = cc.create_proposal(
        db,
        PLANNER,
        "Move PC-27 due date",
        T0,
        changes={"target_date_changes": {story_key: new_due}},
    )
    begun = cc.begin_apply(db, APPROVER, proposal["id"], T1)
    cc.apply_validate(db, proposal["id"], begun["apply_id"], T1)
    cc.apply_snapshot(db, proposal["id"], begun["apply_id"], T1)
    result = cc.apply_finish(db, proposal["id"], begun["apply_id"], T1)

    after = board.board_view(db)
    stories_after = {
        s["key"]: s for epic in after["epics"] for s in epic["stories"]
    }
    assert stories_after[story_key]["due_date"] == new_due
    assert after["state_revision"] == result["new_revision"]
    assert after["state_revision"] == before["state_revision"] + 1

    events = store.history(db, entity_key=proposal["id"])
    assert [e["event_type"] for e in events][0] == "proposal_applied"
    story_events = store.history(db, entity_key=story_key)
    assert story_events[0]["event_type"] == "due_date_changed"
    assert story_events[0]["new_value"] == new_due
