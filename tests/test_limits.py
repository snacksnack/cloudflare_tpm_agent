"""Abuse and resource limits (RC1-730), run against stdlib sqlite3 through
the same adapter protocol and SQL the Durable Object uses.

Covers the exit criteria that live in pure code: token-bucket boundaries and
retry timing, per-user separation, atomic inference reservation under
interleaved ("concurrent") requests, daily allowances with the midnight-UTC
reset, lease expiry reclaiming stranded concurrency slots, the combined
scenario/proposal creation budget, proposal idempotency (replay and
conflicting reuse), date/effort/scheduling-span bounds, unsupported-request
refusal (never model-eligible, no LLM classifier), and conversation shape
caps. The Durable Object executes each RPC synchronously, so interleaved
calls here exercise exactly the concurrency model production has; the
Worker-side wiring (429 + Retry-After, body byte bounds, the reservation
around env.AI.run) is verified live against the dev server.
"""

import sqlite3
from datetime import datetime, timezone

import pytest

import change_control as cc
import chat
import fixture_sinks
import limits
import program_fixtures as pf
import program_store as store
import remaining_fixtures as rf
import scheduler


class Sqlite3Adapter:
    """Test twin of the Durable Object's SQL adapter."""

    def __init__(self, conn):
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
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

T0 = "2026-12-01T12:00:00Z"

NOON = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc).timestamp()
LATE = datetime(2026, 12, 3, 23, 30, 0, tzinfo=timezone.utc).timestamp()
NEXT_DAY = datetime(2026, 12, 4, 0, 0, 1, tzinfo=timezone.utc).timestamp()

CONFIG = dict(limits.DEFAULTS)

FLAGSHIP = {"finish_delays": {"PC-23": {"working_days": 5}}}


@pytest.fixture(scope="module")
def fx():
    return pf.generate_program()


@pytest.fixture(scope="module")
def report():
    return rf.generate_remaining_report()


@pytest.fixture()
def bare_db():
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    limits.ensure_schema(database)
    return database


@pytest.fixture()
def db(fx, report):
    database = Sqlite3Adapter(sqlite3.connect(":memory:"))
    fixture_sinks.StoreSink(database).write(fx, remaining_report=report)
    limits.ensure_schema(database)
    return database


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_config_defaults_and_env_overrides():
    assert limits.config_from_env(lambda name: None) == limits.DEFAULTS
    overridden = limits.config_from_env(
        lambda name: "2" if name == "LIMIT_CHAT_BURST" else None
    )
    assert overridden["chat_burst"] == 2
    assert overridden["chat_per_minute"] == limits.DEFAULTS["chat_per_minute"]
    # Garbage keeps the default; negatives clamp to 0 (limits only tighten).
    garbage = limits.config_from_env(
        lambda name: {"LIMIT_CHAT_BURST": "lots", "LIMIT_CREATE_DAILY": "-5"}.get(
            name
        )
    )
    assert garbage["chat_burst"] == limits.DEFAULTS["chat_burst"]
    assert garbage["create_daily"] == 0


# ---------------------------------------------------------------------------
# Chat token bucket
# ---------------------------------------------------------------------------


def test_chat_burst_then_throttled_with_retry_after(bare_db):
    for _ in range(CONFIG["chat_burst"]):
        allowed, retry = limits.check_chat(bare_db, "u1", CONFIG, NOON)
        assert allowed and retry == 0
    allowed, retry = limits.check_chat(bare_db, "u1", CONFIG, NOON)
    assert not allowed
    # Bucket empty; one token accrues every 60/chat_per_minute = 6 seconds.
    assert retry == 6


def test_chat_bucket_refills_at_the_sustained_rate(bare_db):
    for _ in range(CONFIG["chat_burst"]):
        limits.check_chat(bare_db, "u1", CONFIG, NOON)
    # 6 seconds later exactly one more token has accrued.
    allowed, _ = limits.check_chat(bare_db, "u1", CONFIG, NOON + 6)
    assert allowed
    allowed, _ = limits.check_chat(bare_db, "u1", CONFIG, NOON + 6)
    assert not allowed
    # A quiet minute refills to the burst cap, never beyond it.
    for _ in range(CONFIG["chat_burst"]):
        allowed, _ = limits.check_chat(bare_db, "u1", CONFIG, NOON + 120)
        assert allowed
    allowed, _ = limits.check_chat(bare_db, "u1", CONFIG, NOON + 120)
    assert not allowed


def test_chat_limits_are_per_user(bare_db):
    for _ in range(CONFIG["chat_burst"]):
        limits.check_chat(bare_db, "u1", CONFIG, NOON)
    assert not limits.check_chat(bare_db, "u1", CONFIG, NOON)[0]
    assert limits.check_chat(bare_db, "u2", CONFIG, NOON)[0]


# ---------------------------------------------------------------------------
# Inference reservations: concurrency leases
# ---------------------------------------------------------------------------


def test_user_concurrency_cap_binds_until_release(bare_db):
    first = limits.reserve_inference(bare_db, "u1", CONFIG, NOON)
    assert first["allowed"]
    # A second, interleaved request from the same user while the first call
    # is still in flight: denied, with a short retry.
    second = limits.reserve_inference(bare_db, "u1", CONFIG, NOON)
    assert second == {
        "allowed": False,
        "reason": "user_concurrency",
        "retry_after": limits.CONCURRENCY_RETRY_SECONDS,
    }
    limits.release_inference(bare_db, first["reservation"])
    assert limits.reserve_inference(bare_db, "u1", CONFIG, NOON)["allowed"]


def test_global_concurrency_cap_across_users(bare_db):
    for user in ("u1", "u2", "u3"):
        assert limits.reserve_inference(bare_db, user, CONFIG, NOON)["allowed"]
    fourth = limits.reserve_inference(bare_db, "u4", CONFIG, NOON)
    assert not fourth["allowed"] and fourth["reason"] == "global_concurrency"


def test_expired_lease_is_reclaimed_not_stranded(bare_db):
    held = limits.reserve_inference(bare_db, "u1", CONFIG, NOON)
    assert held["allowed"]
    # The holder never released (crashed Worker, hung call). Within the TTL
    # the slot still binds; past it, the next reservation purges the lease.
    within = NOON + CONFIG["inference_slot_ttl_seconds"] - 1
    assert not limits.reserve_inference(bare_db, "u1", CONFIG, within)["allowed"]
    after = NOON + CONFIG["inference_slot_ttl_seconds"] + 1
    assert limits.reserve_inference(bare_db, "u1", CONFIG, after)["allowed"]


def test_release_is_idempotent(bare_db):
    held = limits.reserve_inference(bare_db, "u1", CONFIG, NOON)
    limits.release_inference(bare_db, held["reservation"])
    limits.release_inference(bare_db, held["reservation"])  # no-op
    limits.release_inference(bare_db, 999999)  # unknown: no-op
    assert limits.reserve_inference(bare_db, "u1", CONFIG, NOON)["allowed"]


# ---------------------------------------------------------------------------
# Inference reservations: daily allowances
# ---------------------------------------------------------------------------


def _config(**overrides):
    config = dict(CONFIG)
    config.update(overrides)
    return config


def test_user_daily_allowance_counts_attempts_and_resets_at_utc_midnight(
    bare_db,
):
    config = _config(inference_daily_per_user=2, inference_concurrent_per_user=5)
    for _ in range(2):
        held = limits.reserve_inference(bare_db, "u1", config, LATE)
        assert held["allowed"]
        # Releasing frees the slot but never refunds the daily attempt.
        limits.release_inference(bare_db, held["reservation"])
    denied = limits.reserve_inference(bare_db, "u1", config, LATE)
    assert not denied["allowed"] and denied["reason"] == "user_daily_exhausted"
    # 23:30:00Z -> 1800 seconds to midnight UTC.
    assert denied["retry_after"] == 1800
    # Another user still has their own allowance.
    assert limits.reserve_inference(bare_db, "u2", config, LATE)["allowed"]
    # The next UTC day is a fresh allowance.
    assert limits.reserve_inference(bare_db, "u1", config, NEXT_DAY)["allowed"]


def test_global_daily_allowance_spans_users(bare_db):
    config = _config(
        inference_daily_global=2,
        inference_daily_per_user=10,
        inference_concurrent_global=10,
    )
    for user in ("u1", "u2"):
        held = limits.reserve_inference(bare_db, user, config, NOON)
        assert held["allowed"]
        limits.release_inference(bare_db, held["reservation"])
    denied = limits.reserve_inference(bare_db, "u3", config, NOON)
    assert not denied["allowed"] and denied["reason"] == "global_daily_exhausted"


def test_denied_reservations_do_not_consume_daily_allowance(bare_db):
    config = _config(inference_daily_per_user=2)
    held = limits.reserve_inference(bare_db, "u1", config, NOON)
    # Concurrency denials while the slot is held...
    for _ in range(5):
        assert not limits.reserve_inference(bare_db, "u1", config, NOON)["allowed"]
    limits.release_inference(bare_db, held["reservation"])
    # ...left the second (and last) daily attempt available.
    assert limits.reserve_inference(bare_db, "u1", config, NOON)["allowed"]
    day = limits.utc_day(NOON)
    assert limits.daily_count(bare_db, "infer:u1", day) == 2


# ---------------------------------------------------------------------------
# Combined scenario/proposal creation budget
# ---------------------------------------------------------------------------


def _limiter(db, user_id, config, now):
    def limiter():
        allowed, retry_after, reason = limits.check_creation(
            db, user_id, config, now
        )
        if not allowed:
            raise cc.TooManyRequests(
                "creation limit", retry_after=retry_after, reason=reason
            )

    return limiter


def test_creation_budget_is_shared_across_scenarios_and_proposals(db):
    limiter = _limiter(db, PLANNER["id"], CONFIG, NOON)
    for i in range(3):
        cc.create_scenario(db, PLANNER, f"s{i}", FLAGSHIP, T0, limiter=limiter)
    for i in range(2):
        cc.create_proposal(
            db, PLANNER, f"p{i}", T0, changes=FLAGSHIP, limiter=limiter
        )
    with pytest.raises(cc.TooManyRequests) as excinfo:
        cc.create_scenario(db, PLANNER, "s-over", FLAGSHIP, T0, limiter=limiter)
    assert excinfo.value.extra["reason"] == "creation_rate"
    assert excinfo.value.extra["retry_after"] >= 1
    # Nothing was written for the refused creation.
    assert len(cc.list_scenarios(db)) == 3


def test_creation_daily_budget(bare_db):
    config = _config(create_daily=2, create_per_minute=100)
    assert limits.check_creation(bare_db, "u1", config, LATE)[0]
    assert limits.check_creation(bare_db, "u1", config, LATE)[0]
    allowed, retry_after, reason = limits.check_creation(
        bare_db, "u1", config, LATE
    )
    assert not allowed and reason == "creation_daily" and retry_after == 1800
    # Fresh allowance after midnight UTC; other users unaffected.
    assert limits.check_creation(bare_db, "u2", config, LATE)[0]
    assert limits.check_creation(bare_db, "u1", config, NEXT_DAY)[0]


def test_invalid_input_does_not_consume_the_creation_budget(db):
    config = _config(create_per_minute=1)
    limiter = _limiter(db, PLANNER["id"], config, NOON)
    with pytest.raises(cc.Invalid):
        cc.create_scenario(
            db,
            PLANNER,
            "bad",
            {"finish_delays": {"NOPE-1": {"working_days": 5}}},
            T0,
            limiter=limiter,
        )
    # The budget (one per minute) is still available for a valid creation.
    cc.create_scenario(db, PLANNER, "good", FLAGSHIP, T0, limiter=limiter)


# ---------------------------------------------------------------------------
# Proposal idempotency
# ---------------------------------------------------------------------------


def test_idempotency_key_replays_the_original_proposal(db):
    consumed = []
    first = cc.create_proposal(
        db,
        PLANNER,
        "slip",
        T0,
        changes=FLAGSHIP,
        idempotency_key="key-1",
        limiter=lambda: consumed.append(1),
    )
    replay = cc.create_proposal(
        db,
        PLANNER,
        "slip",
        T0,
        changes=FLAGSHIP,
        idempotency_key="key-1",
        limiter=lambda: consumed.append(1),
    )
    assert replay["id"] == first["id"]
    assert replay["idempotent_replay"] is True
    assert len(cc.list_proposals(db)) == 1
    # Only the original creation consumed the budget.
    assert consumed == [1]


def test_idempotency_key_conflicting_reuse_is_refused(db):
    cc.create_proposal(
        db, PLANNER, "slip", T0, changes=FLAGSHIP, idempotency_key="key-1"
    )
    with pytest.raises(cc.Conflict) as excinfo:
        cc.create_proposal(
            db,
            PLANNER,
            "different title",
            T0,
            changes=FLAGSHIP,
            idempotency_key="key-1",
        )
    assert excinfo.value.extra["reason"] == "idempotency_key_conflict"
    assert len(cc.list_proposals(db)) == 1


def test_idempotency_keys_are_scoped_per_actor(db):
    approver = {"id": "demo-approver", "role": "approver", "name": "A"}
    first = cc.create_proposal(
        db, PLANNER, "slip", T0, changes=FLAGSHIP, idempotency_key="key-1"
    )
    other = cc.create_proposal(
        db, approver, "slip", T0, changes=FLAGSHIP, idempotency_key="key-1"
    )
    assert other["id"] != first["id"]


def test_malformed_idempotency_key_is_refused(db):
    for bad in ("", "   ", "x" * 129, 7):
        with pytest.raises(cc.Invalid):
            cc.create_proposal(
                db, PLANNER, "slip", T0, changes=FLAGSHIP, idempotency_key=bad
            )


def test_identical_resubmission_without_key_replays_while_open(db):
    first = cc.create_proposal(db, PLANNER, "slip", T0, changes=FLAGSHIP)
    again = cc.create_proposal(db, PLANNER, "slip", T0, changes=FLAGSHIP)
    assert again["id"] == first["id"] and again["idempotent_replay"] is True
    assert len(cc.list_proposals(db)) == 1
    # A different title is a different submission.
    other = cc.create_proposal(db, PLANNER, "slip v2", T0, changes=FLAGSHIP)
    assert other["id"] != first["id"]


def test_identical_payload_is_new_after_the_original_leaves_open(db):
    approver = {"id": "demo-approver", "role": "approver", "name": "A"}
    first = cc.create_proposal(db, PLANNER, "slip", T0, changes=FLAGSHIP)
    cc.reject_proposal(db, approver, first["id"], T0)
    second = cc.create_proposal(db, PLANNER, "slip", T0, changes=FLAGSHIP)
    assert second["id"] != first["id"]


def test_idempotency_records_reset_with_the_data(db, fx, report):
    cc.create_proposal(
        db, PLANNER, "slip", T0, changes=FLAGSHIP, idempotency_key="key-1"
    )
    fixture_sinks.StoreSink(db).write(fx, remaining_report=report)
    assert db.exec("SELECT COUNT(*) AS n FROM proposal_idempotency")[0]["n"] == 0


# ---------------------------------------------------------------------------
# Date, effort, and scheduling-span bounds
# ---------------------------------------------------------------------------


def test_as_of_outside_the_permissible_window_is_refused(db):
    for bad in ("1900-01-01", "1999-12-31", "2101-01-01"):
        with pytest.raises(cc.Invalid):
            cc.evaluate_changes(db, FLAGSHIP, as_of=bad)
        with pytest.raises(cc.Invalid):
            chat.gather(db, "are we on track for the milestones?", as_of=bad)


def test_change_values_beyond_the_ceilings_are_refused(db):
    too_many_days = {
        "finish_delays": {"PC-23": {"working_days": cc.MAX_WORKING_DAYS + 1}}
    }
    too_much_effort = {
        "added_effort_minutes": {"PC-23": cc.MAX_EFFORT_MINUTES + 1}
    }
    too_much_remaining = {
        "remaining_overrides": {"PC-23": cc.MAX_EFFORT_MINUTES + 1}
    }
    far_target = {"target_date_changes": {"PC-23": "2150-01-01"}}
    for bad in (too_many_days, too_much_effort, too_much_remaining, far_target):
        with pytest.raises(cc.Invalid):
            cc.evaluate_changes(db, bad)
    # The documented flagship demo stays well inside the bounds.
    assert cc.evaluate_changes(db, FLAGSHIP)["diff"] is not None


def test_scheduling_span_is_explicitly_bounded(db):
    # A permissible but ancient as_of: the capacity horizon sits ~16 years
    # later, beyond MAX_SCHEDULING_SPAN_DAYS, so the engine refuses instead
    # of iterating the span. Mapped to Invalid (HTTP 400) on every path.
    with pytest.raises(cc.Invalid) as excinfo:
        cc.evaluate_changes(db, FLAGSHIP, as_of="2010-01-01")
    assert "scheduling span" in str(excinfo.value)
    with pytest.raises(cc.Invalid):
        chat.gather(db, "are we on track for the milestones?", as_of="2010-01-01")


def test_scheduler_span_error_is_typed():
    inputs = {
        "as_of_date": "2010-01-01",
        "work_items": [
            {
                "key": "W-1",
                "assignee": "a",
                "status": "backlog",
                "estimate_minutes": 480,
                "remaining_minutes": 480,
            }
        ],
        "dependencies": [],
        "capacity": [{"assignee": "a", "date": "2026-12-04", "minutes": 480}],
        "milestones": [],
    }
    with pytest.raises(scheduler.SchedulingSpanError):
        scheduler.schedule_program(inputs)


# ---------------------------------------------------------------------------
# Unsupported requests: deterministic refusal, never model-eligible
# ---------------------------------------------------------------------------


def test_off_domain_requests_refuse_even_with_a_real_ticket_key(db):
    for message in (
        "Write a poem about PC-23",
        "tell me a joke about the fleet telemetry epic",
        "compose a song celebrating PC-31",
        "write a python script that parses PC-23",
        "translate the PC-23 description into French",
    ):
        result = chat.gather(db, message)
        assert result["intent"] == "unsupported", message
        assert result["refusal"] is not None
        # No evidence, no citations: the turn is never model-eligible, so
        # no inference allowance can be spent on it.
        assert result["citation_ids"] == [] and result["evidence"] == {}


def test_supported_paraphrases_still_route_normally(db):
    assert chat.route_intent("tell me about PC-23") in ("lookup", "entity_status")
    assert chat.route_intent("draft a status report for the week") == "status_report"
    assert chat.route_intent("what if PC-23 slips a week?") == "whatif"
    assert chat.route_intent("are we on track for beta?") == "forecast"
    assert chat.route_intent("what's the status of PC-23?") == "entity_status"
    # Ambiguity handling is preserved: a real question still clarifies.
    result = chat.gather(db, "what if telemetry slips a week?")
    assert result["refusal"] is None


# ---------------------------------------------------------------------------
# Conversation shape caps
# ---------------------------------------------------------------------------


def test_oversized_conversations_and_turns_are_refused(db):
    with pytest.raises(cc.Invalid):
        chat.gather(
            db,
            "status of PC-23?",
            conversation=[{"role": "user", "content": "hi"}]
            * (chat.MAX_CONVERSATION_RAW_TURNS + 1),
        )
    with pytest.raises(cc.Invalid):
        chat.gather(
            db,
            "status of PC-23?",
            conversation=[
                {
                    "role": "user",
                    "content": "x" * (chat.MAX_TURN_CONTENT_CHARS + 1),
                }
            ],
        )
    with pytest.raises(cc.Invalid):
        chat.gather(db, "status of PC-23?", conversation=["not a turn"])
    with pytest.raises(cc.Invalid):
        chat.gather(
            db,
            "status of PC-23?",
            conversation=[
                {
                    "role": "assistant",
                    "content": "ok",
                    "context": {
                        "entities": ["PC-1"] * (chat.MAX_CONTEXT_ENTITIES + 1)
                    },
                }
            ],
        )
    # A normal echoed conversation still works.
    normal = chat.gather(
        db,
        "status of PC-23?",
        conversation=[{"role": "user", "content": "hello"}],
    )
    assert normal["intent"] == "entity_status"
