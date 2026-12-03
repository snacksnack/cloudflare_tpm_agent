"""Server-side abuse and resource limits (RC1-730).

Pure Python over the program_store db adapter protocol, so pytest runs the
same SQL the Durable Object runs. All counters live in the Durable Object's
SQLite - the one place every Worker instance, browser tab, and surface
(web, curl, a future Slack adapter) converges - so the limits hold across
concurrent requests and Worker isolates. The Durable Object executes each
RPC synchronously with no awaits, so a check-and-consume here is atomic by
construction; multi-row writes additionally share one db.transaction.

What is bounded (defaults in DEFAULTS, each overridable by the LIMIT_* env
var of the same lowercase name):

- Chat requests: a token bucket per verified user. Capacity is the burst
  allowance; tokens refill at the per-minute rate. EVERY chat request that
  reaches the Durable Object consumes a token - valid, refused, clarified,
  or invalid alike - so malformed spam costs the same as real traffic.
- Inference calls: reserved atomically BEFORE the model is called.
  A reservation checks, in order: the per-user daily allowance, the global
  daily allowance, the per-user concurrency cap, and the global concurrency
  cap, then increments the daily counters and takes a concurrency slot in
  one transaction. Daily allowances count reserved attempts (a validator
  rejection or AI error still counts; a request denied before reservation
  does not) and reset at midnight UTC - this is a call-count allowance, not
  a dollar-spend cap. Slots are leases: release() frees one, and a slot
  older than slot_ttl_seconds is expired by the next reservation, so a
  crashed Worker or a hung call cannot strand concurrency forever.
- Scenario/proposal creation: one combined per-user budget (token bucket
  per minute plus a daily counter), consumed just before the row is
  written - idempotent replays and validation failures do not consume it.

Denials carry retry_after_seconds (whole seconds, >= 1) so the Worker can
return 429 with a Retry-After header. Nothing in this module stores message
content, prompts, or credentials: scopes are role-free user ids and fixed
labels, and counters are numbers and timestamps only.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

# Configurable defaults (RC1-730). Keys double as the lowercase form of the
# LIMIT_* environment variable that overrides each one.
DEFAULTS = {
    "chat_per_minute": 10,
    "chat_burst": 3,
    "inference_concurrent_per_user": 1,
    "inference_concurrent_global": 3,
    "inference_daily_per_user": 100,
    "inference_daily_global": 300,
    "create_per_minute": 5,
    "create_daily": 50,
    "inference_slot_ttl_seconds": 120,
    "max_body_bytes": 65536,
}

# Suggested retry for a concurrency denial: the in-flight call it waits on
# normally finishes in a few seconds.
CONCURRENCY_RETRY_SECONDS = 5

SCHEMA_STATEMENTS = [
    # Token-bucket state, one row per scope ("chat:<user>", "create:<user>").
    "CREATE TABLE IF NOT EXISTS rate_buckets ("
    "  scope TEXT PRIMARY KEY,"
    "  tokens REAL NOT NULL,"
    "  updated_at REAL NOT NULL)",
    # Daily counters keyed by UTC day ("infer:<user>", "infer:global",
    # "create:<user>"). A new day means a new row: that IS the midnight-UTC
    # reset; old rows are purged opportunistically.
    "CREATE TABLE IF NOT EXISTS daily_counters ("
    "  scope TEXT NOT NULL,"
    "  day TEXT NOT NULL,"
    "  count INTEGER NOT NULL,"
    "  PRIMARY KEY (scope, day))",
    # In-flight inference reservations (leases).
    "CREATE TABLE IF NOT EXISTS inference_slots ("
    "  id INTEGER PRIMARY KEY,"
    "  user_id TEXT NOT NULL,"
    "  acquired_at REAL NOT NULL)",
]


def ensure_schema(db):
    for statement in SCHEMA_STATEMENTS:
        db.exec(statement)


def config_from_env(getter):
    """Build the limits config: DEFAULTS, each overridable by its LIMIT_*
    environment variable (e.g. LIMIT_CHAT_PER_MINUTE). A missing or
    non-integer value keeps the default; values below 0 are clamped to 0
    (0 disables the limited action entirely - limits only ever tighten)."""
    config = {}
    for key, default in DEFAULTS.items():
        raw = getter(f"LIMIT_{key.upper()}")
        try:
            value = int(str(raw)) if raw is not None else default
        except ValueError:
            value = default
        config[key] = max(0, value)
    return config


def utc_day(now):
    """UTC calendar day of an epoch timestamp - daily allowances reset when
    this changes, i.e. at midnight UTC."""
    return datetime.fromtimestamp(now, tz=timezone.utc).date().isoformat()


def seconds_until_utc_midnight(now):
    moment = datetime.fromtimestamp(now, tz=timezone.utc)
    next_midnight = datetime(
        moment.year, moment.month, moment.day, tzinfo=timezone.utc
    ) + timedelta(days=1)
    return max(1, math.ceil((next_midnight - moment).total_seconds()))


# ---------------------------------------------------------------------------
# Token buckets (per-minute rates with burst)
# ---------------------------------------------------------------------------


def take_token(db, scope, capacity, per_minute, now):
    """Consume one token from the scope's bucket. Returns
    (allowed, retry_after_seconds). The bucket holds at most `capacity`
    tokens (the burst allowance) and refills at `per_minute` tokens per 60
    seconds (the sustained rate). A full bucket answers `capacity` requests
    back to back; after that, one more every 60/per_minute seconds."""
    if capacity <= 0 or per_minute <= 0:
        return False, 60
    rate = per_minute / 60.0
    rows = db.exec(
        "SELECT tokens, updated_at FROM rate_buckets WHERE scope = ?", scope
    )
    if rows:
        elapsed = max(0.0, now - rows[0]["updated_at"])
        tokens = min(float(capacity), rows[0]["tokens"] + elapsed * rate)
    else:
        tokens = float(capacity)
    if tokens >= 1.0:
        _write_bucket(db, scope, tokens - 1.0, now)
        return True, 0
    _write_bucket(db, scope, tokens, now)
    return False, max(1, math.ceil((1.0 - tokens) / rate))


def _write_bucket(db, scope, tokens, now):
    db.exec("DELETE FROM rate_buckets WHERE scope = ?", scope)
    db.exec(
        "INSERT INTO rate_buckets (scope, tokens, updated_at) VALUES (?, ?, ?)",
        scope,
        tokens,
        now,
    )


# ---------------------------------------------------------------------------
# Daily counters (midnight-UTC reset)
# ---------------------------------------------------------------------------


def daily_count(db, scope, day):
    rows = db.exec(
        "SELECT count FROM daily_counters WHERE scope = ? AND day = ?", scope, day
    )
    return rows[0]["count"] if rows else 0


def _bump_daily(db, scope, day):
    current = daily_count(db, scope, day)
    db.exec(
        "DELETE FROM daily_counters WHERE scope = ? AND day = ?", scope, day
    )
    db.exec(
        "INSERT INTO daily_counters (scope, day, count) VALUES (?, ?, ?)",
        scope,
        day,
        current + 1,
    )


def _purge_stale_days(db, day):
    db.exec("DELETE FROM daily_counters WHERE day < ?", day)


# ---------------------------------------------------------------------------
# Chat request rate (every chat request counts)
# ---------------------------------------------------------------------------


def check_chat(db, user_id, config, now):
    """Consume one chat-request token for the user. Returns
    (allowed, retry_after_seconds)."""
    return take_token(
        db,
        f"chat:{user_id}",
        config["chat_burst"],
        config["chat_per_minute"],
        now,
    )


# ---------------------------------------------------------------------------
# Inference reservations (daily allowances + concurrency leases)
# ---------------------------------------------------------------------------


def reserve_inference(db, user_id, config, now):
    """Atomically reserve one inference call for the user.

    Returns one of:
      {"allowed": True, "reservation": <int id>}
      {"allowed": False, "reason": "user_daily_exhausted"
                                 | "global_daily_exhausted",
       "retry_after": <seconds until midnight UTC>}
      {"allowed": False, "reason": "user_concurrency" | "global_concurrency",
       "retry_after": CONCURRENCY_RETRY_SECONDS}

    Daily counters increment only on a successful reservation (an attempt =
    a reserved call); release() never decrements them. Expired leases are
    purged first, so an abandoned slot frees itself after
    inference_slot_ttl_seconds.
    """
    day = utc_day(now)

    def _reserve():
        db.exec(
            "DELETE FROM inference_slots WHERE acquired_at < ?",
            now - config["inference_slot_ttl_seconds"],
        )
        _purge_stale_days(db, day)
        if daily_count(db, f"infer:{user_id}", day) >= config[
            "inference_daily_per_user"
        ]:
            return {
                "allowed": False,
                "reason": "user_daily_exhausted",
                "retry_after": seconds_until_utc_midnight(now),
            }
        if daily_count(db, "infer:global", day) >= config[
            "inference_daily_global"
        ]:
            return {
                "allowed": False,
                "reason": "global_daily_exhausted",
                "retry_after": seconds_until_utc_midnight(now),
            }
        user_slots = db.exec(
            "SELECT COUNT(*) AS n FROM inference_slots WHERE user_id = ?",
            user_id,
        )[0]["n"]
        if user_slots >= config["inference_concurrent_per_user"]:
            return {
                "allowed": False,
                "reason": "user_concurrency",
                "retry_after": CONCURRENCY_RETRY_SECONDS,
            }
        total_slots = db.exec("SELECT COUNT(*) AS n FROM inference_slots")[0][
            "n"
        ]
        if total_slots >= config["inference_concurrent_global"]:
            return {
                "allowed": False,
                "reason": "global_concurrency",
                "retry_after": CONCURRENCY_RETRY_SECONDS,
            }
        db.exec(
            "INSERT INTO inference_slots (user_id, acquired_at) VALUES (?, ?)",
            user_id,
            now,
        )
        reservation = db.exec("SELECT MAX(id) AS id FROM inference_slots")[0][
            "id"
        ]
        _bump_daily(db, f"infer:{user_id}", day)
        _bump_daily(db, "infer:global", day)
        return {"allowed": True, "reservation": reservation}

    return db.transaction(_reserve)


def release_inference(db, reservation):
    """Free one concurrency slot. Idempotent: releasing an unknown or
    already-released reservation is a no-op (the lease TTL is the backstop
    for callers that never get here)."""
    db.exec("DELETE FROM inference_slots WHERE id = ?", reservation)
    return {"released": True}


# ---------------------------------------------------------------------------
# Scenario/proposal creation budget (combined)
# ---------------------------------------------------------------------------


def check_creation(db, user_id, config, now):
    """Consume one unit of the user's combined scenario/proposal creation
    budget. Returns (allowed, retry_after_seconds, reason); reason is None
    when allowed, else "creation_rate" or "creation_daily"."""
    day = utc_day(now)

    def _check():
        if daily_count(db, f"create:{user_id}", day) >= config["create_daily"]:
            return False, seconds_until_utc_midnight(now), "creation_daily"
        allowed, retry_after = take_token(
            db,
            f"create:{user_id}",
            config["create_per_minute"],
            config["create_per_minute"],
            now,
        )
        if not allowed:
            return False, retry_after, "creation_rate"
        _bump_daily(db, f"create:{user_id}", day)
        return True, 0, None

    return db.transaction(_check)
