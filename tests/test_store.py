"""Program state store: schema, seeding through the sink, persistence, and
the read APIs - run against stdlib sqlite3 through the same adapter protocol
the Durable Object uses (RC1-705)."""

import sqlite3

import pytest

import fixture_sinks
import program_fixtures as pf
import program_store as store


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


@pytest.fixture(scope="module")
def fx():
    return pf.generate_program()


@pytest.fixture()
def db(fx):
    adapter = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(adapter).write(fx)
    return adapter


# -- schema + seeding -------------------------------------------------------


def test_seed_counts_match_fixture(db, fx):
    counts = store.stats(db)["counts"]
    assert counts["epics"] == len(fx["epics"])
    assert counts["stories"] == len(fx["stories"])
    assert counts["dependencies"] == len(fx["dependencies"])
    assert counts["history_events"] == len(fx["history"])
    assert counts["milestones"] == len(fx["milestones"])
    assert counts["team"] == len(fx["team"])
    assert counts["sprints"] == len(fx["sprints"])
    assert counts["sprint_capacity"] == len(fx["sprints"]) * len(fx["team"])
    assert counts["scenarios"] == 0 and counts["proposals"] == 0


def test_seed_is_idempotent(db, fx):
    before = store.stats(db)["counts"]
    fixture_sinks.StoreSink(db).write(fx)
    assert store.stats(db)["counts"] == before


def test_meta_records_seed_and_digest(db, fx):
    meta = store.get_meta(db)
    assert meta["seed"] == pf.DEFAULT_SEED
    assert meta["reference_date"] == pf.DEFAULT_REFERENCE_DATE
    assert meta["fixture_digest"] == pf.fixture_digest(fx)


def test_persistence_across_reopen(tmp_path, fx):
    path = tmp_path / "program.sqlite"
    first = Sqlite3Adapter(sqlite3.connect(path))
    fixture_sinks.StoreSink(first).write(fx)
    first.conn.close()

    reopened = Sqlite3Adapter(sqlite3.connect(path))
    assert store.stats(reopened)["counts"]["stories"] == len(fx["stories"])
    assert store.get_entity(reopened, "PC-23")["status"] == "in_progress"
    reopened.conn.close()


def test_reset_clears_data_but_keeps_schema(db, fx):
    store.reset_data(db)
    counts = store.stats(db)["counts"]
    assert all(n == 0 for n in counts.values())
    fixture_sinks.StoreSink(db).write(fx)  # schema intact, reseed works
    assert store.stats(db)["counts"]["stories"] == len(fx["stories"])


# -- entity lookup ----------------------------------------------------------


def test_get_story(db):
    story = store.get_entity(db, "PC-23")
    assert story["kind"] == "story"
    assert story["assignee_name"] == "Marcus Webb"
    assert story["epic_name"] == "Edge Rate Limiting"
    assert isinstance(story["labels"], list)
    blocker_keys = {b["key"] for b in story["direct_blockers"]}
    assert blocker_keys == {"PC-14", "PC-20"}
    dependent_keys = {d["key"] for d in story["direct_dependents"]}
    assert dependent_keys == {"PC-24"}


def test_get_epic_rollup(db, fx):
    epic = store.get_entity(db, "PC-1")
    assert epic["kind"] == "epic"
    assert epic["owner_name"] == "Priya Raman"
    rollup = epic["rollup"]
    expected = [s for s in fx["stories"] if s["epic_key"] == "PC-1"]
    assert rollup["stories_total"] == len(expected)
    assert rollup["status_counts"]["done"] == sum(
        1 for s in expected if s["status"] == "done"
    )
    assert 0 < rollup["percent_complete"] < 100
    assert epic["milestones"][0]["id"] == "telemetry-ga"


def test_get_milestone_sprint_member(db, fx):
    milestone = store.get_entity(db, "march-launch")
    assert milestone["kind"] == "milestone"
    assert {e["key"] for e in milestone["epics"]} == {"PC-2", "PC-3", "PC-4"}

    sprint = store.get_entity(db, fx["meta"]["current_sprint_id"])
    assert sprint["kind"] == "sprint"
    assert len(sprint["capacity"]) == len(fx["team"])
    assert sprint["stories"]

    member = store.get_entity(db, "marcus")
    assert member["kind"] == "team_member"
    assert any(s["key"] == "PC-23" for s in member["stories"])


def test_get_unknown_entity(db):
    assert store.get_entity(db, "PC-999") is None


# -- fuzzy search -----------------------------------------------------------


def test_search_rate_limiting_finds_owner_answer(db):
    results = store.search(db, "the story about rate limiting - who owns it?")
    assert results
    top_keys = [r["key"] for r in results[:4]]
    assert "PC-23" in top_keys
    pc23 = next(r for r in results if r["key"] == "PC-23")
    assert pc23["assignee"] == "marcus"


def test_search_tolerates_typos(db):
    results = store.search(db, "rate limitng ingest")
    assert any(r["key"] == "PC-23" for r in results)


def test_search_exact_key_short_circuits(db):
    results = store.search(db, "pc-23")
    assert len(results) == 1
    assert results[0]["key"] == "PC-23"
    assert results[0]["score"] == 100.0


def test_search_finds_epics_too(db):
    results = store.search(db, "fleet telemetry")
    assert any(r["kind"] == "epic" and r["key"] == "PC-1" for r in results)


def test_search_nonsense_returns_empty(db):
    assert store.search(db, "xylophone quarterly zeppelin") == []
    assert store.search(db, "") == []


def test_search_respects_limit(db):
    assert len(store.search(db, "telemetry", limit=3)) == 3


# -- dependency traversal ---------------------------------------------------


def test_transitive_blockers(db):
    graph = store.dependencies(db, "PC-28", direction="blockers")
    keys = {n["key"] for n in graph["blockers"]["nodes"]}
    # Full upstream chain including the long cross-epic one.
    assert {"PC-26", "PC-25", "PC-14", "PC-13", "PC-11", "PC-10"} <= keys
    depths = {n["key"]: n["depth"] for n in graph["blockers"]["nodes"]}
    assert depths["PC-26"] == 1
    assert depths["PC-10"] > depths["PC-14"] > depths["PC-26"]
    # Unresolved = not done: the engine is still in progress.
    assert "PC-26" in graph["blockers"]["unresolved"]
    assert "PC-10" not in graph["blockers"]["unresolved"]


def test_transitive_dependents(db):
    graph = store.dependencies(db, "PC-11", direction="dependents")
    keys = {n["key"] for n in graph["dependents"]["nodes"]}
    assert {"PC-14", "PC-26", "PC-28", "PC-30", "PC-38", "PC-42"} <= keys


def test_direct_only_traversal(db):
    graph = store.dependencies(db, "PC-28", direction="both", transitive=False)
    assert {n["key"] for n in graph["blockers"]["nodes"]} == {"PC-26"}
    assert {n["key"] for n in graph["dependents"]["nodes"]} == {"PC-29", "PC-30"}


def test_dependencies_unknown_story(db):
    assert store.dependencies(db, "PC-999") is None


# -- history ----------------------------------------------------------------


def test_history_for_entity(db, fx):
    events = store.history(db, entity_key="PC-27")
    assert events
    assert all(e["entity_key"] == "PC-27" for e in events)
    assert any(e["event_type"] == "due_date_changed" for e in events)
    stamps = [e["occurred_at"] for e in events]
    assert stamps == sorted(stamps, reverse=True)
    assert events[0]["actor_name"]  # join with team worked


def test_history_since_filter(db):
    since = "2026-11-24"
    events = store.history(db, since=since)
    assert events
    assert all(e["occurred_at"] >= since for e in events)


def test_history_type_actor_and_limit(db, fx):
    assignee_changes = store.history(db, event_type="assignee_changed")
    assert any(e["entity_key"] == "PC-14" for e in assignee_changes)

    by_actor = store.history(db, actor="sofia", limit=5)
    assert 0 < len(by_actor) <= 5
    assert all(e["actor_id"] == "sofia" for e in by_actor)

    everything = store.history(db, limit=500)
    assert len(everything) == len(fx["history"])
