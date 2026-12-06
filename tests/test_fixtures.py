"""Fixture generator: determinism, PRD metadata coverage, seeded
imperfections, and internal consistency (RC1-705)."""

import hashlib
from datetime import date, timedelta

import program_fixtures as pf

REF = date.fromisoformat(pf.DEFAULT_REFERENCE_DATE)

# Golden digest of the default fixture. Any intentional catalog or generator
# change moves it (update via `python src/program_fixtures.py --digest`);
# an unintentional move means determinism broke.
GOLDEN_DIGEST = "29393341a2973bf1d9c0f1cf0d608c39ceeb816e72ab607a750072e7b9c462cc"


def fixture():
    return pf.generate_program()


def stories_by_key(fx):
    return {s["key"]: s for s in fx["stories"]}


# -- determinism ------------------------------------------------------------


def test_repeated_generation_is_byte_identical():
    a = pf.canonical_json(pf.generate_program())
    b = pf.canonical_json(pf.generate_program())
    assert a == b
    assert hashlib.sha256(a.encode()).hexdigest() == pf.fixture_digest(
        pf.generate_program()
    )


def test_explicit_arguments_match_defaults():
    explicit = pf.generate_program(
        seed=pf.DEFAULT_SEED, reference_date=pf.DEFAULT_REFERENCE_DATE
    )
    assert pf.canonical_json(explicit) == pf.canonical_json(pf.generate_program())


def test_different_seed_changes_output():
    assert pf.canonical_json(pf.generate_program(seed=8)) != pf.canonical_json(
        pf.generate_program(seed=7)
    )


def test_different_reference_date_shifts_dates_deterministically():
    a1 = pf.generate_program(reference_date="2027-01-15")
    a2 = pf.generate_program(reference_date="2027-01-15")
    assert pf.canonical_json(a1) == pf.canonical_json(a2)
    assert a1["meta"]["reference_date"] == "2027-01-15"
    assert a1["epics"][0]["target_date"] == (
        date(2027, 1, 15) + timedelta(days=45)
    ).isoformat()


def test_golden_digest():
    digest = pf.fixture_digest(pf.generate_program())
    assert digest == GOLDEN_DIGEST


def test_fixture_numbers_are_rpc_stable():
    # A Workers RPC hop turns 3.0 into 3; int-only fixtures keep the
    # canonical bytes identical on both sides of the DO boundary.
    def no_floats(value):
        if isinstance(value, float):
            return False
        if isinstance(value, dict):
            return all(no_floats(v) for v in value.values())
        if isinstance(value, list):
            return all(no_floats(v) for v in value)
        return True

    assert no_floats(pf.generate_program())


# -- PRD metadata coverage --------------------------------------------------


def test_catalog_shape():
    fx = fixture()
    assert len(fx["epics"]) == 5
    assert len(fx["stories"]) == 34
    assert len(fx["team"]) == 6
    assert len(fx["sprints"]) == 11
    assert len(fx["milestones"]) == 3
    assert fx["meta"]["seed"] == pf.DEFAULT_SEED
    assert fx["meta"]["reference_date"] == pf.DEFAULT_REFERENCE_DATE


def test_story_fields_complete():
    fx = fixture()
    for story in fx["stories"]:
        assert story["status"] in pf.STORY_STATUSES
        assert story["title"] and len(story["description"]) > 40
        assert story["priority"] in ("P0", "P1", "P2", "P3")
        assert isinstance(story["labels"], list) and story["labels"]
        assert story["created_at"]
        if story["status"] == "done":
            assert story["started_at"] and story["completed_at"]
        if story["status"] == "backlog":
            assert story["started_at"] is None and story["completed_at"] is None


def test_pc23_supports_prd_c2_c3_examples():
    # C2: "The story about rate limiting - who owns it?"
    # C3: "When did PC-23 start, and when will it finish?"
    story = stories_by_key(fixture())["PC-23"]
    assert "rate limiting" in story["title"].lower()
    assert story["status"] == "in_progress"
    assert story["assignee"] == "marcus"
    assert story["estimate_days"] is not None
    assert story["started_at"] is not None
    assert story["due_date"] is not None


def test_dependencies_valid_and_acyclic():
    fx = fixture()
    keys = set(stories_by_key(fx))
    edges = [(d["blocker_key"], d["blocked_key"]) for d in fx["dependencies"]]
    assert len(edges) == len(set(edges)), "duplicate edges"
    for blocker, blocked in edges:
        assert blocker in keys and blocked in keys
        assert blocker != blocked
    # Kahn's algorithm: all nodes drain only if the graph is acyclic.
    indegree = {k: 0 for k in keys}
    for _, blocked in edges:
        indegree[blocked] += 1
    frontier = [k for k, d in indegree.items() if d == 0]
    drained = 0
    while frontier:
        node = frontier.pop()
        drained += 1
        for blocker, blocked in edges:
            if blocker == node:
                indegree[blocked] -= 1
                if indegree[blocked] == 0:
                    frontier.append(blocked)
    assert drained == len(keys)


def test_cross_epic_dependencies_exist():
    fx = fixture()
    by_key = stories_by_key(fx)
    cross = [
        d
        for d in fx["dependencies"]
        if by_key[d["blocker_key"]]["epic_key"] != by_key[d["blocked_key"]]["epic_key"]
    ]
    assert len(cross) >= 3


def test_long_transitive_chain():
    fx = fixture()
    edges = {(d["blocker_key"], d["blocked_key"]) for d in fx["dependencies"]}
    chain = ["PC-10", "PC-11", "PC-14", "PC-26", "PC-28", "PC-30"]
    for blocker, blocked in zip(chain, chain[1:]):
        assert (blocker, blocked) in edges


def test_blocked_story_has_unfinished_blocker():
    fx = fixture()
    by_key = stories_by_key(fx)
    blocked = [s for s in fx["stories"] if s["status"] == "blocked"]
    assert blocked
    for story in blocked:
        blockers = [
            by_key[d["blocker_key"]]
            for d in fx["dependencies"]
            if d["blocked_key"] == story["key"]
        ]
        assert any(b["status"] != "done" for b in blockers)


def test_history_covers_all_event_types_and_every_story():
    fx = fixture()
    types = {e["event_type"] for e in fx["history"]}
    assert {
        "created",
        "status_changed",
        "estimate_changed",
        "due_date_changed",
        "assignee_changed",
    } <= types
    created = {e["entity_key"] for e in fx["history"] if e["event_type"] == "created"}
    assert created == set(stories_by_key(fx))
    for event in fx["history"]:
        assert event["actor"] in {m["id"] for m in fx["team"]}
    # Ids follow global time order.
    ordered = sorted(fx["history"], key=lambda e: e["id"])
    stamps = [e["occurred_at"] for e in ordered]
    assert stamps == sorted(stamps)


def test_history_is_plausibly_backdated():
    fx = fixture()
    ref_iso = REF.isoformat()
    for event in fx["history"]:
        assert event["occurred_at"][:10] <= ref_iso
    # C7 needs recent activity: several events within the last 7 days.
    week_ago = (REF - timedelta(days=7)).isoformat()
    recent = [e for e in fx["history"] if e["occurred_at"][:10] >= week_ago]
    assert len(recent) >= 5


def test_no_weekend_timestamps():
    fx = fixture()
    stamps = [e["occurred_at"] for e in fx["history"]] + [
        s[f] for s in fx["stories"] for f in ("created_at", "started_at", "completed_at")
        if s[f]
    ]
    assert all(date.fromisoformat(t[:10]).weekday() < 5 for t in stamps)


def test_work_never_starts_before_a_finished_blocker():
    # Starting while a blocker is still open is a deliberate, engine-recorded
    # assumption (PC-27, PC-28); starting before a blocker that later closed
    # would contradict the dependency graph.
    fx = fixture()
    by_key = stories_by_key(fx)
    for d in fx["dependencies"]:
        blocker, blocked = by_key[d["blocker_key"]], by_key[d["blocked_key"]]
        if blocked["started_at"] and blocker["completed_at"]:
            assert blocked["started_at"] > blocker["completed_at"], d


def test_history_values_agree_with_story_fields():
    # Every field's change chain is continuous, and its last value is the
    # story's current value: the history replays to the stored record.
    fx = fixture()
    by_key = stories_by_key(fx)
    fields = {
        "status": "status",
        "estimate_days": "estimate_days",
        "due_date": "due_date",
        "assignee": "assignee",
        "sprint_id": "sprint_id",
    }
    for key, story in by_key.items():
        events = sorted(
            (e for e in fx["history"] if e["entity_key"] == key), key=lambda e: e["id"]
        )
        for field, story_field in fields.items():
            chain = [e for e in events if e["field"] == field]
            for a, b in zip(chain, chain[1:]):
                assert a["new_value"] == b["old_value"], (key, field)
            if chain:
                assert str(chain[-1]["new_value"]) == str(story[story_field]), (key, field)


def test_hand_picked_changes_seeded():
    # RC1-735: "what changed?" has real material - re-estimates, a due-date
    # slip, review rework, and unplanned work joining the running sprint.
    fx = fixture()
    h = fx["history"]

    def of(key, event_type):
        return [
            (e["old_value"], e["new_value"])
            for e in sorted(h, key=lambda e: e["id"])
            if e["entity_key"] == key and e["event_type"] == event_type
        ]

    assert of("PC-26", "estimate_changed") == [(None, "3"), ("3", "5")]
    assert of("PC-14", "estimate_changed") == [(None, "5"), ("5", "8")]
    assert of("PC-42", "estimate_changed") == [(None, "2"), ("2", "3")]
    assert of("PC-23", "due_date_changed") == [("2026-11-30", "2026-12-04")]
    assert of("PC-21", "status_changed") == [
        ("backlog", "in_progress"),
        ("in_progress", "in_review"),
        ("in_review", "in_progress"),
        ("in_progress", "in_review"),
    ]
    current = fx["sprints"][3]
    assert current["id"] == fx["meta"]["current_sprint_id"]
    unplanned = stories_by_key(fx)["PC-43"]
    assert unplanned["sprint_id"] == current["id"]
    assert unplanned["created_at"][:10] > current["starts_on"]
    assert of("PC-43", "sprint_changed") == [(None, current["id"])]


def test_story_timestamps_ordered():
    for story in fixture()["stories"]:
        if story["started_at"]:
            assert story["created_at"] <= story["started_at"]
        if story["completed_at"]:
            assert story["started_at"] <= story["completed_at"]
            assert story["completed_at"][:10] <= REF.isoformat()


def test_sprints_and_capacity():
    fx = fixture()
    member_ids = {m["id"] for m in fx["team"]}
    current = [s for s in fx["sprints"] if s["id"] == fx["meta"]["current_sprint_id"]]
    assert len(current) == 1
    assert current[0]["starts_on"] <= REF.isoformat() <= current[0]["ends_on"]
    # The capacity calendar outlasts every milestone target, so no forecast
    # hits the calendar's edge.
    last_end = max(s["ends_on"] for s in fx["sprints"])
    assert all(m["target_date"] < last_end for m in fx["milestones"])
    for sprint in fx["sprints"]:
        assert sprint["starts_on"] < sprint["ends_on"]
        assert set(sprint["capacity"]) == member_ids
        for days in sprint["capacity"].values():
            assert 0 < days <= 10


# -- seeded data-quality problems (C9 inputs) -------------------------------


def test_unestimated_stories_seeded():
    unestimated = [s for s in fixture()["stories"] if s["estimate_days"] is None]
    assert len(unestimated) >= 3
    assert any(s["status"] == "in_progress" for s in unestimated)


def test_stale_in_progress_story_seeded():
    fx = fixture()
    story = stories_by_key(fx)["PC-16"]
    assert story["status"] == "in_progress"
    assert story["started_at"][:10] <= (REF - timedelta(days=21)).isoformat()
    events = [e for e in fx["history"] if e["entity_key"] == "PC-16"]
    # Carried over at each sprint close since it started (sprint-21 -> 23);
    # those moves are bookkeeping, not activity.
    moves = [(e["old_value"], e["new_value"]) for e in events if e["event_type"] == "sprint_changed"]
    assert moves == [("sprint-21", "sprint-22"), ("sprint-22", story["sprint_id"])]
    last_touch = max(
        e["occurred_at"] for e in events if e["event_type"] != "sprint_changed"
    )
    assert last_touch[:10] <= (REF - timedelta(days=14)).isoformat()


def test_overdue_story_seeded_with_slipped_due_date():
    fx = fixture()
    story = stories_by_key(fx)["PC-27"]
    assert story["status"] != "done"
    assert story["due_date"] < REF.isoformat()
    slips = [
        e
        for e in fx["history"]
        if e["entity_key"] == "PC-27" and e["event_type"] == "due_date_changed"
    ]
    assert slips and slips[0]["new_value"] == story["due_date"]


def test_overloaded_assignee_seeded():
    fx = fixture()
    current_id = fx["meta"]["current_sprint_id"]
    current = next(s for s in fx["sprints"] if s["id"] == current_id)
    load = sum(
        s["estimate_days"] or 0.0
        for s in fx["stories"]
        if s["sprint_id"] == current_id
        and s["assignee"] == "marcus"
        and s["status"] not in ("done",)
    )
    assert load > current["capacity"]["marcus"] * 1.5
