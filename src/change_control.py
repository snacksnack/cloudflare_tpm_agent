"""Scenarios, proposals, and the apply pipeline (RC1-707).

Pure Python over the program_store db adapter protocol, so pytest runs the
same SQL the Durable Object runs. No Cloudflare/Workers imports; the Worker
and DO wire these functions to HTTP and RPC in src/entry.py.

Model:

- A *scenario* is a named, persisted overlay of changes on the baseline
  program. Its change set keeps the engine's change kinds distinct
  (docs/scheduling.md): target_date_changes, finish_delays,
  added_effort_minutes, and remaining_overrides. Scenarios are exploratory
  drafts: creating, editing, or deleting one never touches program state and
  is not program history.
- A *what-if evaluation* runs the deterministic engine over the current
  store plus a change set and returns baseline, scenario, and diff, stamped
  with the as_of_date and the store's state_revision so the diff is
  reproducible: same revision + same changes = same result.
- A *proposal* binds an exact change set to the state it was computed
  against: the normalized changes, the resolved mutation list (absolute
  old -> new values, relative deltas resolved at creation time), the
  computed impact, and base_revision. Applying is refused once the state
  revision moves (stale-proposal rejection) or any recorded old value no
  longer matches (defense in depth against edits that bypassed the
  revision counter).
- *Applying* is coordinated by ApplyChangesWorkflow (validate -> snapshot ->
  apply). Each step is an RPC into the Durable Object. Two separate
  guarantees make the final step safe: it runs in one synchronous DO call
  with every precondition re-checked first, so no concurrent request
  interleaves with it (isolation); and its writes - the mutations, their
  history events, the revision bump, the applied marker, and the audit
  event - share one db.transaction, so a failure mid-apply rolls back to
  exactly the pre-apply state (atomicity; failure-injection tested). The
  apply step is also idempotent per apply_id, so Workflow retries and
  duplicate deliveries cannot double-apply.

Proposal lifecycle: open -> applying -> applied, open -> rejected, and
open/applying -> stale (apply attempt found the base revision outdated or a
precondition changed). Terminal states: applied, rejected, stale.

Every state-changing proposal event and every applied mutation appends a
history event (PRD C7); the LLM never calls anything in this module.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import auth
import program_store
import schedule_adapter
import scheduler

# Required role per operation. The Worker checks before calling the Durable
# Object and the DO checks again before acting; tests/test_change_control.py
# asserts the full matrix.
REQUIRED_ROLES = {
    "program_read": "viewer",
    "scenario_read": "viewer",
    "scenario_create": "planner",
    "scenario_update": "planner",
    "scenario_delete": "planner",
    "whatif_evaluate": "viewer",
    "proposal_read": "viewer",
    "proposal_create": "planner",
    "proposal_reject": "approver",
    "proposal_apply": "approver",
}

CHANGE_KINDS = (
    "target_date_changes",
    "finish_delays",
    "added_effort_minutes",
    "remaining_overrides",
)

OPEN = "open"
APPLYING = "applying"
APPLIED = "applied"
REJECTED = "rejected"
STALE = "stale"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """Typed error that maps to an HTTP status in the Worker."""

    status = 500
    code = "error"

    def __init__(self, detail, **extra):
        super().__init__(detail)
        self.detail = detail
        self.extra = extra

    def payload(self):
        return {"error": self.detail, "code": self.code, **self.extra}


class Invalid(ApiError):
    status = 400
    code = "invalid"


class Unauthorized(ApiError):
    status = 401
    code = "unauthorized"


class Forbidden(ApiError):
    status = 403
    code = "forbidden"


class NotFound(ApiError):
    status = 404
    code = "not_found"


class Conflict(ApiError):
    status = 409
    code = "conflict"


class TooManyRequests(ApiError):
    """Rate or concurrency limit hit (RC1-730). The Worker maps the
    retry_after extra onto a Retry-After header."""

    status = 429
    code = "rate_limited"


def require_role(actor, operation):
    """Raise Forbidden unless the actor's role satisfies the operation."""
    required = REQUIRED_ROLES[operation]
    if not auth.has_role(actor, required):
        raise Forbidden(
            f"{operation} requires the {required} role",
            required_role=required,
            actor_role=(actor or {}).get("role"),
        )
    return actor


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _next_id(db, kind, prefix):
    key = f"id_counter_{kind}"
    rows = db.exec("SELECT value FROM meta WHERE key = ?", key)
    n = (json.loads(rows[0]["value"]) if rows else 0) + 1
    db.exec("DELETE FROM meta WHERE key = ?", key)
    db.exec("INSERT INTO meta (key, value) VALUES (?, ?)", key, json.dumps(n))
    return f"{prefix}-{n}"


# Permissible date window and effort ceilings (RC1-730). Every as_of,
# target date, and not-before date flows through _iso_date; every effort
# amount through _positive_int. The window plus the engine's
# MAX_SCHEDULING_SPAN_DAYS bound the scheduler's calendar iteration; the
# effort ceilings bound working-day arithmetic (add_working_days iterates
# once per day). Five work-years of effort on one story is far beyond any
# legitimate demo.
DATE_MIN = "2000-01-01"
DATE_MAX = "2100-12-31"
MAX_WORKING_DAYS = 1300  # five 260-working-day years
MAX_EFFORT_MINUTES = MAX_WORKING_DAYS * scheduler.MINUTES_PER_EFFORT_DAY


def _iso_date(value, label):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Invalid(f"{label} must be an ISO date, got {value!r}")
    normalized = parsed.isoformat()
    if not (DATE_MIN <= normalized <= DATE_MAX):
        raise Invalid(
            f"{label} must be between {DATE_MIN} and {DATE_MAX}, got {value!r}"
        )
    return normalized


def _positive_int(value, label, minimum=1, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise Invalid(f"{label} must be an integer >= {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        raise Invalid(f"{label} must be <= {maximum}, got {value!r}")
    return value


def _append_event(
    db, entity_key, event_type, actor_id, occurred_at, field=None, old=None, new=None
):
    def _text(value):
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return json.dumps(value, sort_keys=True)
        return str(value)

    db.exec(
        "INSERT INTO history_events (entity_key, event_type, field, old_value,"
        " new_value, actor_id, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        entity_key,
        event_type,
        field,
        _text(old),
        _text(new),
        actor_id,
        occurred_at,
    )


def _as_of(db, as_of=None):
    if as_of is not None:
        return _iso_date(as_of, "as_of")
    reference = program_store.get_meta(db).get("reference_date")
    if reference is None:
        raise Conflict("no program data seeded", reason="not_seeded")
    return reference


# ---------------------------------------------------------------------------
# Change-set validation
# ---------------------------------------------------------------------------


def normalize_changes(db, changes):
    """Validate a change set against the current program and return the
    normalized dict (only the four known kinds, every target existing,
    every value well-formed). The three date/effort change kinds and the
    remaining-effort override stay distinct; nothing is coerced between
    them."""
    if not isinstance(changes, dict):
        raise Invalid("changes must be an object")
    unknown = sorted(set(changes) - set(CHANGE_KINDS))
    if unknown:
        raise Invalid(f"unknown change kinds: {unknown}", known_kinds=list(CHANGE_KINDS))

    story_keys = {row["key"] for row in db.exec("SELECT key FROM stories")}
    milestone_ids = {row["id"] for row in db.exec("SELECT id FROM milestones")}

    def _story(key, kind):
        if key not in story_keys:
            raise Invalid(f"{kind}: no story {key!r}")
        return key

    normalized = {}
    for key, value in (changes.get("target_date_changes") or {}).items():
        if key not in story_keys and key not in milestone_ids:
            raise Invalid(f"target_date_changes: no story or milestone {key!r}")
        normalized.setdefault("target_date_changes", {})[key] = _iso_date(
            value, f"target_date_changes[{key}]"
        )
    for key, spec in (changes.get("finish_delays") or {}).items():
        _story(key, "finish_delays")
        if not isinstance(spec, dict) or set(spec) not in (
            {"working_days"},
            {"not_before"},
        ):
            raise Invalid(
                f"finish_delays[{key}] must be {{'working_days': n}} or"
                f" {{'not_before': iso}}, got {spec!r}"
            )
        if "working_days" in spec:
            _positive_int(
                spec["working_days"],
                f"finish_delays[{key}].working_days",
                maximum=MAX_WORKING_DAYS,
            )
        else:
            spec = {
                "not_before": _iso_date(
                    spec["not_before"], f"finish_delays[{key}].not_before"
                )
            }
        normalized.setdefault("finish_delays", {})[key] = dict(spec)
    for key, minutes in (changes.get("added_effort_minutes") or {}).items():
        _story(key, "added_effort_minutes")
        _positive_int(
            minutes, f"added_effort_minutes[{key}]", maximum=MAX_EFFORT_MINUTES
        )
        normalized.setdefault("added_effort_minutes", {})[key] = minutes
    for key, minutes in (changes.get("remaining_overrides") or {}).items():
        _story(key, "remaining_overrides")
        _positive_int(
            minutes,
            f"remaining_overrides[{key}]",
            minimum=0,
            maximum=MAX_EFFORT_MINUTES,
        )
        normalized.setdefault("remaining_overrides", {})[key] = minutes

    if not normalized:
        raise Invalid("change set is empty")
    return normalized


# ---------------------------------------------------------------------------
# What-if evaluation
# ---------------------------------------------------------------------------


def evaluate_changes(db, changes, as_of=None):
    """Deterministic engine run over the current store plus a change set.

    Stamped with as_of_date and state_revision: the same revision and
    changes always reproduce the same baseline, scenario, and diff."""
    normalized = normalize_changes(db, changes)
    as_of_date = _as_of(db, as_of)
    inputs = schedule_adapter.engine_inputs_from_db(db, as_of_date)
    try:
        result = scheduler.apply_scenario(inputs, normalized)
    except scheduler.SchedulingSpanError as exc:
        raise Invalid(str(exc))
    return {
        "as_of_date": as_of_date,
        "state_revision": program_store.get_revision(db),
        "changes": normalized,
        "baseline": result["baseline"],
        "scenario": result["scenario"],
        "diff": result["diff"],
    }


def evaluate_scenario(db, scenario_id, as_of=None):
    scenario = get_scenario(db, scenario_id)
    evaluation = evaluate_changes(db, scenario["changes"], as_of=as_of)
    evaluation["scenario_id"] = scenario_id
    return evaluation


# ---------------------------------------------------------------------------
# Scenario CRUD
# ---------------------------------------------------------------------------


def _scenario_payload(row):
    payload = dict(row)
    payload["changes"] = json.loads(row["changes"])
    return payload


def create_scenario(db, actor, name, changes, now, limiter=None):
    """`limiter` (RC1-730): a callable that raises TooManyRequests when the
    actor's combined scenario/proposal creation budget is spent. Called
    after validation succeeds and just before the write, so invalid input
    never consumes the budget."""
    require_role(actor, "scenario_create")
    if not name or not str(name).strip():
        raise Invalid("scenario name required")
    normalized = normalize_changes(db, changes)
    if limiter is not None:
        limiter()
    scenario_id = _next_id(db, "scenario", "SCN")
    db.exec(
        "INSERT INTO scenarios (id, name, created_by, created_at, changes)"
        " VALUES (?, ?, ?, ?, ?)",
        scenario_id,
        str(name).strip(),
        actor["id"],
        now,
        json.dumps(normalized, sort_keys=True),
    )
    return get_scenario(db, scenario_id)


def list_scenarios(db):
    rows = db.exec("SELECT * FROM scenarios ORDER BY created_at, id")
    return [_scenario_payload(row) for row in rows]


def get_scenario(db, scenario_id):
    rows = db.exec("SELECT * FROM scenarios WHERE id = ?", scenario_id)
    if not rows:
        raise NotFound(f"no scenario {scenario_id!r}")
    return _scenario_payload(rows[0])


def update_scenario(db, actor, scenario_id, now, name=None, changes=None):
    require_role(actor, "scenario_update")
    get_scenario(db, scenario_id)  # existence check
    if name is None and changes is None:
        raise Invalid("nothing to update: provide name and/or changes")
    if name is not None:
        if not str(name).strip():
            raise Invalid("scenario name required")
        db.exec(
            "UPDATE scenarios SET name = ? WHERE id = ?",
            str(name).strip(),
            scenario_id,
        )
    if changes is not None:
        normalized = normalize_changes(db, changes)
        db.exec(
            "UPDATE scenarios SET changes = ? WHERE id = ?",
            json.dumps(normalized, sort_keys=True),
            scenario_id,
        )
    db.exec(
        "UPDATE scenarios SET updated_by = ?, updated_at = ? WHERE id = ?",
        actor["id"],
        now,
        scenario_id,
    )
    return get_scenario(db, scenario_id)


def delete_scenario(db, actor, scenario_id):
    """Delete a scenario draft. Proposals keep their own copy of the change
    set (and the resolved mutations), so deleting the scenario they came
    from never alters them; their scenario_id becomes a historical pointer."""
    require_role(actor, "scenario_delete")
    get_scenario(db, scenario_id)  # existence check
    # Clear the pointer before deleting: the DO's SQLite enforces the
    # proposals.scenario_id foreign key.
    db.exec(
        "UPDATE proposals SET scenario_id = NULL WHERE scenario_id = ?", scenario_id
    )
    db.exec("DELETE FROM scenarios WHERE id = ?", scenario_id)
    return {"deleted": scenario_id}


# ---------------------------------------------------------------------------
# Proposals
# ---------------------------------------------------------------------------

_PROPOSAL_JSON_FIELDS = ("changes", "impact", "mutations", "snapshot", "apply_result")


def _proposal_row(db, proposal_id):
    rows = db.exec("SELECT * FROM proposals WHERE id = ?", proposal_id)
    if not rows:
        raise NotFound(f"no proposal {proposal_id!r}")
    return rows[0]


def _proposal_payload(row):
    payload = dict(row)
    for field in _PROPOSAL_JSON_FIELDS:
        if payload.get(field) is not None:
            payload[field] = json.loads(payload[field])
    return payload


def list_proposals(db, status=None):
    if status is not None:
        rows = db.exec(
            "SELECT * FROM proposals WHERE status = ? ORDER BY created_at, id", status
        )
    else:
        rows = db.exec("SELECT * FROM proposals ORDER BY created_at, id")
    return [_proposal_payload(row) for row in rows]


def get_proposal(db, proposal_id):
    return _proposal_payload(_proposal_row(db, proposal_id))


def _resolve_mutations(db, normalized, evaluation):
    """Resolve a normalized change set into the exact mutation list the
    apply step will execute: absolute old -> new values, with every
    relative input (working-day delays, added effort) resolved against the
    state and baseline forecast the proposal is bound to."""
    story_rows = {
        row["key"]: row
        for row in db.exec("SELECT key, due_date, estimate_days FROM stories")
    }
    milestone_rows = {
        row["id"]: row for row in db.exec("SELECT id, target_date FROM milestones")
    }
    reports = {
        row["story_key"]: row["remaining_minutes"]
        for row in db.exec(
            "SELECT story_key, remaining_minutes FROM remaining_reports"
        )
    }
    constraints = {
        row["story_key"]: row["not_before"]
        for row in db.exec("SELECT story_key, not_before FROM finish_constraints")
    }
    overrides = normalized.get("remaining_overrides", {})
    added = normalized.get("added_effort_minutes", {})
    both = sorted(set(overrides) & set(added))
    if both:
        raise Invalid(
            f"stories {both} appear in both remaining_overrides and"
            " added_effort_minutes; combine them into a single remaining"
            " override so the applied value is unambiguous"
        )

    mutations = []
    for key, to in sorted(normalized.get("target_date_changes", {}).items()):
        if key in story_rows:
            mutations.append(
                {
                    "op": "set_due_date",
                    "story_key": key,
                    "from": story_rows[key]["due_date"],
                    "to": to,
                }
            )
        else:
            mutations.append(
                {
                    "op": "set_milestone_target",
                    "milestone_id": key,
                    "from": milestone_rows[key]["target_date"],
                    "to": to,
                }
            )
    for key, spec in sorted(normalized.get("finish_delays", {}).items()):
        if "not_before" in spec:
            to = spec["not_before"]
        else:
            base_finish = evaluation["baseline"]["items"][key]["finish_date"]
            if base_finish is None:
                raise Invalid(
                    f"cannot bind the finish delay for {key}: the baseline has"
                    " no forecast finish to delay from"
                )
            to = scheduler.add_working_days(
                date.fromisoformat(base_finish), spec["working_days"]
            ).isoformat()
        mutations.append(
            {
                "op": "set_finish_not_before",
                "story_key": key,
                "from": constraints.get(key),
                "to": to,
            }
        )
    for key, minutes in sorted(overrides.items()):
        mutations.append(
            {
                "op": "set_remaining",
                "story_key": key,
                "from_minutes": reports.get(key),
                "to_minutes": minutes,
            }
        )
    for key, minutes in sorted(added.items()):
        estimate = story_rows[key]["estimate_days"]
        if estimate is None:
            raise Invalid(
                f"cannot bind added effort for {key}: the story has no"
                " estimate; propose an explicit remaining override instead"
            )
        mutation = {
            "op": "add_effort",
            "story_key": key,
            "minutes": minutes,
            "estimate_days_from": estimate,
            "estimate_days_to": estimate
            + minutes / scheduler.MINUTES_PER_EFFORT_DAY,
            "remaining_minutes_from": reports.get(key),
            "remaining_minutes_to": (
                reports[key] + minutes if key in reports else None
            ),
        }
        mutations.append(mutation)
    return mutations


def _request_hash(title, scenario_id, changes, as_of):
    """Stable digest of a proposal-creation request, for idempotency-key
    conflict detection (RC1-730)."""
    return hashlib.sha256(
        json.dumps(
            {
                "title": str(title).strip(),
                "scenario_id": scenario_id,
                "changes": changes,
                "as_of": as_of,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def create_proposal(
    db,
    actor,
    title,
    now,
    scenario_id=None,
    changes=None,
    as_of=None,
    idempotency_key=None,
    limiter=None,
):
    """Create a proposal. Duplicate-safe (RC1-730):

    - `idempotency_key` (optional, client-supplied, scoped per actor): a
      retried request with the same key and the same payload returns the
      original proposal (`idempotent_replay`); the same key with a
      DIFFERENT payload is a 409 conflict, never a silent reuse.
    - Without a key, an identical resubmission - same actor, title,
      normalized change set, and state revision, while the original is
      still open - also returns the original instead of a twin. Once the
      revision moves or the original leaves `open`, an identical payload
      is a genuinely new proposal again.

    `limiter` is the combined creation budget (see create_scenario); it is
    consumed only when a new row will actually be written - replays and
    validation failures are free.
    """
    require_role(actor, "proposal_create")
    if not title or not str(title).strip():
        raise Invalid("proposal title required")
    if idempotency_key is not None and (
        not isinstance(idempotency_key, str)
        or not idempotency_key.strip()
        or len(idempotency_key) > 128
    ):
        raise Invalid("idempotency_key must be a non-empty string of at most"
                      " 128 characters")
    if scenario_id is not None:
        changes = get_scenario(db, scenario_id)["changes"]
    if changes is None:
        raise Invalid("provide scenario_id or changes")

    request_hash = _request_hash(title, scenario_id, changes, as_of)
    if idempotency_key is not None:
        rows = db.exec(
            "SELECT request_hash, proposal_id FROM proposal_idempotency"
            " WHERE key = ? AND actor_id = ?",
            idempotency_key,
            actor["id"],
        )
        if rows:
            if rows[0]["request_hash"] != request_hash:
                raise Conflict(
                    "idempotency_key was already used for a different"
                    " proposal payload",
                    reason="idempotency_key_conflict",
                )
            replay = get_proposal(db, rows[0]["proposal_id"])
            replay["idempotent_replay"] = True
            return replay

    normalized = normalize_changes(db, changes)
    current_revision = program_store.get_revision(db)
    duplicates = db.exec(
        "SELECT id FROM proposals WHERE created_by = ? AND title = ?"
        " AND changes = ? AND base_revision = ? AND status = ?"
        " ORDER BY id LIMIT 1",
        actor["id"],
        str(title).strip(),
        json.dumps(normalized, sort_keys=True),
        current_revision,
        OPEN,
    )
    if duplicates:
        replay = get_proposal(db, duplicates[0]["id"])
        replay["idempotent_replay"] = True
        return replay

    if limiter is not None:
        limiter()
    evaluation = evaluate_changes(db, changes, as_of=as_of)
    normalized = evaluation["changes"]
    mutations = _resolve_mutations(db, normalized, evaluation)
    impact = {
        "as_of_date": evaluation["as_of_date"],
        "state_revision": evaluation["state_revision"],
        "diff": evaluation["diff"],
        # Critical-path membership under both runs (RC1-710): the review UI
        # shows which stories enter or leave the critical path, not just
        # field changes, and the full baseline/scenario runs are not stored.
        "critical_path": {
            "baseline": evaluation["baseline"]["critical_path"]["critical_keys"],
            "scenario": evaluation["scenario"]["critical_path"]["critical_keys"],
        },
    }
    proposal_id = _next_id(db, "proposal", "PRP")

    def _write():
        db.exec(
            "INSERT INTO proposals (id, scenario_id, title, status, created_by,"
            " created_at, changes, impact, base_revision, mutations)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            proposal_id,
            scenario_id,
            str(title).strip(),
            OPEN,
            actor["id"],
            now,
            json.dumps(normalized, sort_keys=True),
            json.dumps(impact, sort_keys=True),
            evaluation["state_revision"],
            json.dumps(mutations, sort_keys=True),
        )
        if idempotency_key is not None:
            db.exec(
                "INSERT INTO proposal_idempotency (key, actor_id,"
                " request_hash, proposal_id) VALUES (?, ?, ?, ?)",
                idempotency_key,
                actor["id"],
                request_hash,
                proposal_id,
            )
        _append_event(
            db,
            proposal_id,
            "proposal_created",
            actor["id"],
            now,
            new={
                "title": str(title).strip(),
                "base_revision": evaluation["state_revision"],
                "mutations": len(mutations),
            },
        )

    db.transaction(_write)
    return get_proposal(db, proposal_id)


def reject_proposal(db, actor, proposal_id, now, note=None):
    require_role(actor, "proposal_reject")
    row = _proposal_row(db, proposal_id)
    if row["status"] != OPEN:
        raise Conflict(
            f"proposal {proposal_id} is {row['status']}; only open proposals"
            " can be rejected"
        )
    def _write():
        db.exec(
            "UPDATE proposals SET status = ?, decided_by = ?, decided_at = ?,"
            " decision_note = ? WHERE id = ?",
            REJECTED,
            actor["id"],
            now,
            note,
            proposal_id,
        )
        _append_event(db, proposal_id, "proposal_rejected", actor["id"], now, new=note)

    db.transaction(_write)
    return get_proposal(db, proposal_id)


# ---------------------------------------------------------------------------
# Apply pipeline
# ---------------------------------------------------------------------------


def _mark_stale(db, row, actor_id, now, detail):
    def _write():
        db.exec(
            "UPDATE proposals SET status = ?, decided_by = ?, decided_at = ?,"
            " decision_note = ? WHERE id = ?",
            STALE,
            actor_id,
            now,
            detail,
            row["id"],
        )
        _append_event(db, row["id"], "proposal_stale", actor_id, now, new=detail)

    db.transaction(_write)


def _stale_revision(db, row, actor_id, now, current):
    detail = (
        f"base revision {row['base_revision']} is no longer current"
        f" (state revision is {current}); re-evaluate and re-propose"
    )
    _mark_stale(db, row, actor_id, now, detail)
    return Conflict(
        detail,
        base_revision=row["base_revision"],
        current_revision=current,
        proposal_status=STALE,
    )


def _precondition_mismatches(db, mutations):
    """Recorded old values that no longer match the live state. Empty when
    the proposal's exact change set still applies cleanly."""
    reports = {
        row["story_key"]: row["remaining_minutes"]
        for row in db.exec(
            "SELECT story_key, remaining_minutes FROM remaining_reports"
        )
    }
    constraints = {
        row["story_key"]: row["not_before"]
        for row in db.exec("SELECT story_key, not_before FROM finish_constraints")
    }
    mismatches = []

    def _expect(mutation, field_label, expected, current):
        if current != expected:
            mismatches.append(
                {
                    "op": mutation["op"],
                    "key": mutation.get("story_key") or mutation.get("milestone_id"),
                    "field": field_label,
                    "expected": expected,
                    "current": current,
                }
            )

    for mutation in mutations:
        op = mutation["op"]
        if op == "set_due_date":
            rows = db.exec(
                "SELECT due_date FROM stories WHERE key = ?", mutation["story_key"]
            )
            _expect(
                mutation,
                "due_date",
                mutation["from"],
                rows[0]["due_date"] if rows else "<missing story>",
            )
        elif op == "set_milestone_target":
            rows = db.exec(
                "SELECT target_date FROM milestones WHERE id = ?",
                mutation["milestone_id"],
            )
            _expect(
                mutation,
                "target_date",
                mutation["from"],
                rows[0]["target_date"] if rows else "<missing milestone>",
            )
        elif op == "set_finish_not_before":
            _expect(
                mutation,
                "not_before",
                mutation["from"],
                constraints.get(mutation["story_key"]),
            )
        elif op == "set_remaining":
            _expect(
                mutation,
                "remaining_minutes",
                mutation["from_minutes"],
                reports.get(mutation["story_key"]),
            )
        elif op == "add_effort":
            rows = db.exec(
                "SELECT estimate_days FROM stories WHERE key = ?",
                mutation["story_key"],
            )
            _expect(
                mutation,
                "estimate_days",
                mutation["estimate_days_from"],
                rows[0]["estimate_days"] if rows else "<missing story>",
            )
            _expect(
                mutation,
                "remaining_minutes",
                mutation["remaining_minutes_from"],
                reports.get(mutation["story_key"]),
            )
    return mismatches


def begin_apply(db, actor, proposal_id, now):
    """Approve a proposal for application: role check (approver), freshness
    check against the live state revision, and allocation of the apply_id
    that makes the Workflow's apply step idempotent. Re-invoking while the
    proposal is already applying returns the same apply_id instead of
    minting a second apply attempt."""
    require_role(actor, "proposal_apply")
    row = _proposal_row(db, proposal_id)
    if row["status"] == APPLYING:
        return {
            "proposal_id": proposal_id,
            "apply_id": row["apply_id"],
            "status": APPLYING,
            "resumed": True,
        }
    if row["status"] != OPEN:
        raise Conflict(
            f"proposal {proposal_id} is {row['status']}; only open proposals"
            " can be applied",
            proposal_status=row["status"],
        )
    current = program_store.get_revision(db)
    if row["base_revision"] != current:
        raise _stale_revision(db, row, actor["id"], now, current)
    apply_id = _next_id(db, "apply", "APL")
    db.exec(
        "UPDATE proposals SET status = ?, decided_by = ?, decided_at = ?,"
        " apply_id = ? WHERE id = ?",
        APPLYING,
        actor["id"],
        now,
        apply_id,
        proposal_id,
    )
    return {
        "proposal_id": proposal_id,
        "apply_id": apply_id,
        "status": APPLYING,
        "resumed": False,
    }


def _require_applying(row, apply_id):
    if row["status"] != APPLYING:
        raise Conflict(
            f"proposal {row['id']} is {row['status']}, not applying",
            proposal_status=row["status"],
        )
    if row["apply_id"] != apply_id:
        raise Conflict(
            f"apply id mismatch for proposal {row['id']}",
            expected_apply_id=row["apply_id"],
        )


def apply_validate(db, proposal_id, apply_id, now):
    """Workflow step 1: preconditions. Read-only on success; marks the
    proposal stale when the revision moved or a recorded old value changed."""
    row = _proposal_row(db, proposal_id)
    if row["status"] == APPLIED and row["apply_id"] == apply_id:
        return {"already_applied": True}
    _require_applying(row, apply_id)
    current = program_store.get_revision(db)
    if row["base_revision"] != current:
        raise _stale_revision(db, row, row["decided_by"], now, current)
    mismatches = _precondition_mismatches(db, json.loads(row["mutations"]))
    if mismatches:
        detail = "recorded old values no longer match the live state"
        _mark_stale(db, row, row["decided_by"], now, detail)
        raise Conflict(detail, mismatches=mismatches, proposal_status=STALE)
    return {
        "already_applied": False,
        "proposal_id": proposal_id,
        "base_revision": row["base_revision"],
        "mutation_count": len(json.loads(row["mutations"])),
    }


def apply_snapshot(db, proposal_id, apply_id, now):
    """Workflow step 2: capture the pre-apply state of every affected row
    onto the proposal. Idempotent: a second call returns the stored
    snapshot unchanged."""
    row = _proposal_row(db, proposal_id)
    if row["status"] == APPLIED and row["apply_id"] == apply_id:
        return json.loads(row["snapshot"])
    _require_applying(row, apply_id)
    if row["snapshot"] is not None:
        return json.loads(row["snapshot"])
    mutations = json.loads(row["mutations"])
    story_keys = sorted(
        {m["story_key"] for m in mutations if "story_key" in m}
    )
    milestone_ids = sorted(
        {m["milestone_id"] for m in mutations if "milestone_id" in m}
    )
    snapshot = {
        "captured_at": now,
        "state_revision": program_store.get_revision(db),
        "stories": {},
        "milestones": {},
        "remaining_reports": {},
        "finish_constraints": {},
    }
    for key in story_keys:
        rows = db.exec("SELECT * FROM stories WHERE key = ?", key)
        snapshot["stories"][key] = rows[0] if rows else None
        rows = db.exec("SELECT * FROM remaining_reports WHERE story_key = ?", key)
        snapshot["remaining_reports"][key] = rows[0] if rows else None
        rows = db.exec("SELECT * FROM finish_constraints WHERE story_key = ?", key)
        snapshot["finish_constraints"][key] = rows[0] if rows else None
    for mid in milestone_ids:
        rows = db.exec("SELECT * FROM milestones WHERE id = ?", mid)
        snapshot["milestones"][mid] = rows[0] if rows else None
    db.exec(
        "UPDATE proposals SET snapshot = ? WHERE id = ?",
        json.dumps(snapshot, sort_keys=True),
        proposal_id,
    )
    return snapshot


def _upsert_remaining(db, story_key, minutes, actor_id, now):
    db.exec("DELETE FROM remaining_reports WHERE story_key = ?", story_key)
    db.exec(
        "INSERT INTO remaining_reports (story_key, remaining_minutes,"
        " reported_by, reported_on) VALUES (?, ?, ?, ?)",
        story_key,
        minutes,
        actor_id,
        now[:10],
    )


def _apply_mutation(db, mutation, actor_id, now):
    op = mutation["op"]
    if op == "set_due_date":
        db.exec(
            "UPDATE stories SET due_date = ? WHERE key = ?",
            mutation["to"],
            mutation["story_key"],
        )
        _append_event(
            db,
            mutation["story_key"],
            "due_date_changed",
            actor_id,
            now,
            field="due_date",
            old=mutation["from"],
            new=mutation["to"],
        )
    elif op == "set_milestone_target":
        db.exec(
            "UPDATE milestones SET target_date = ? WHERE id = ?",
            mutation["to"],
            mutation["milestone_id"],
        )
        _append_event(
            db,
            mutation["milestone_id"],
            "target_date_changed",
            actor_id,
            now,
            field="target_date",
            old=mutation["from"],
            new=mutation["to"],
        )
    elif op == "set_finish_not_before":
        db.exec(
            "DELETE FROM finish_constraints WHERE story_key = ?",
            mutation["story_key"],
        )
        db.exec(
            "INSERT INTO finish_constraints (story_key, not_before, reported_by,"
            " reported_on) VALUES (?, ?, ?, ?)",
            mutation["story_key"],
            mutation["to"],
            actor_id,
            now[:10],
        )
        _append_event(
            db,
            mutation["story_key"],
            "finish_constraint_changed",
            actor_id,
            now,
            field="not_before",
            old=mutation["from"],
            new=mutation["to"],
        )
    elif op == "set_remaining":
        _upsert_remaining(
            db, mutation["story_key"], mutation["to_minutes"], actor_id, now
        )
        _append_event(
            db,
            mutation["story_key"],
            "remaining_effort_changed",
            actor_id,
            now,
            field="remaining_minutes",
            old=mutation["from_minutes"],
            new=mutation["to_minutes"],
        )
    elif op == "add_effort":
        db.exec(
            "UPDATE stories SET estimate_days = ? WHERE key = ?",
            mutation["estimate_days_to"],
            mutation["story_key"],
        )
        _append_event(
            db,
            mutation["story_key"],
            "estimate_changed",
            actor_id,
            now,
            field="estimate_days",
            old=mutation["estimate_days_from"],
            new=mutation["estimate_days_to"],
        )
        if mutation["remaining_minutes_to"] is not None:
            _upsert_remaining(
                db,
                mutation["story_key"],
                mutation["remaining_minutes_to"],
                actor_id,
                now,
            )
            _append_event(
                db,
                mutation["story_key"],
                "remaining_effort_changed",
                actor_id,
                now,
                field="remaining_minutes",
                old=mutation["remaining_minutes_from"],
                new=mutation["remaining_minutes_to"],
            )
    else:  # unreachable for proposals this module created
        raise Invalid(f"unknown mutation op {op!r}")


def apply_finish(db, proposal_id, apply_id, now):
    """Workflow step 3: validate, then write transactionally. Every
    precondition is re-checked first; only then are the mutations, their
    audit events, the revision bump, and the status flip written, inside a
    single db.transaction - they commit together or roll back together.
    Idempotent per apply_id: a retry after success returns the recorded
    result without touching state again."""
    row = _proposal_row(db, proposal_id)
    if row["status"] == APPLIED:
        if row["apply_id"] == apply_id:
            return json.loads(row["apply_result"])
        raise Conflict(
            f"proposal {proposal_id} was already applied by a different"
            " apply attempt",
            proposal_status=APPLIED,
        )
    _require_applying(row, apply_id)
    current = program_store.get_revision(db)
    if row["base_revision"] != current:
        raise _stale_revision(db, row, row["decided_by"], now, current)
    mutations = json.loads(row["mutations"])
    mismatches = _precondition_mismatches(db, mutations)
    if mismatches:
        detail = "recorded old values no longer match the live state"
        _mark_stale(db, row, row["decided_by"], now, detail)
        raise Conflict(detail, mismatches=mismatches, proposal_status=STALE)

    actor_id = row["decided_by"]

    def _write():
        # One transaction: the mutations, their history events, the revision
        # bump, the applied marker, and the proposal_applied audit event
        # commit together or roll back together. A failure mid-apply leaves
        # no partial change (verified by a failure-injection test).
        for mutation in mutations:
            _apply_mutation(db, mutation, actor_id, now)
        new_revision = program_store.bump_revision(db)
        result = {
            "proposal_id": proposal_id,
            "apply_id": apply_id,
            "applied_at": now,
            "base_revision": row["base_revision"],
            "new_revision": new_revision,
            "mutations_applied": len(mutations),
        }
        db.exec(
            "UPDATE proposals SET status = ?, applied_at = ?, apply_result = ?"
            " WHERE id = ?",
            APPLIED,
            now,
            json.dumps(result, sort_keys=True),
            proposal_id,
        )
        _append_event(
            db,
            proposal_id,
            "proposal_applied",
            actor_id,
            now,
            new={
                "base_revision": row["base_revision"],
                "new_revision": new_revision,
                "mutations": len(mutations),
                "stories": sorted(
                    {m.get("story_key") for m in mutations if m.get("story_key")}
                ),
            },
        )
        return result

    return db.transaction(_write)
