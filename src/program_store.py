"""Program state schema and queries (RC1-705).

Pure Python, no Cloudflare/Workers imports. Every function takes a `db`
adapter exposing two methods:

    db.exec(query: str, *params) -> list[dict]   # rows as plain dicts
    db.transaction(fn) -> fn()                   # fn's writes commit together
                                                 # or roll back together when
                                                 # fn raises (RC1-707)

Two adapters exist: the tests wrap stdlib sqlite3, and the Durable Object in
src/entry.py wraps `ctx.storage` (exec over `storage.sql`, transaction over
`storage.transactionSync`). The SQL here is the single source of truth for
both, so pytest exercises the same statements the DO runs.

Return values are dicts/lists/scalars only (no tuples): they cross the
Workers RPC boundary unchanged.
"""

from __future__ import annotations

import difflib
import json

import program_fixtures

STORY_STATUSES = ["backlog", "in_progress", "blocked", "in_review", "done"]

# One statement per entry: stdlib sqlite3's execute() takes a single statement.
# scenarios/proposals are created now, empty until RC1-707 (what-ifs + review).
SCHEMA_STATEMENTS = [
    "CREATE TABLE IF NOT EXISTS meta ("
    "  key TEXT PRIMARY KEY,"
    "  value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS team ("
    "  id TEXT PRIMARY KEY,"
    "  name TEXT NOT NULL,"
    "  role TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sprints ("
    "  id TEXT PRIMARY KEY,"
    "  name TEXT NOT NULL,"
    "  starts_on TEXT NOT NULL,"
    "  ends_on TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sprint_capacity ("
    "  sprint_id TEXT NOT NULL REFERENCES sprints(id),"
    "  member_id TEXT NOT NULL REFERENCES team(id),"
    "  capacity_days REAL NOT NULL,"
    "  PRIMARY KEY (sprint_id, member_id))",
    "CREATE TABLE IF NOT EXISTS epics ("
    "  key TEXT PRIMARY KEY,"
    "  name TEXT NOT NULL,"
    "  goal TEXT NOT NULL,"
    "  status TEXT NOT NULL,"
    "  owner_id TEXT REFERENCES team(id),"
    "  target_date TEXT)",
    "CREATE TABLE IF NOT EXISTS stories ("
    "  key TEXT PRIMARY KEY,"
    "  title TEXT NOT NULL,"
    "  description TEXT NOT NULL,"
    "  epic_key TEXT NOT NULL REFERENCES epics(key),"
    "  assignee_id TEXT REFERENCES team(id),"
    "  status TEXT NOT NULL CHECK (status IN "
    "    ('backlog','in_progress','blocked','in_review','done')),"
    "  estimate_days REAL,"
    "  priority TEXT NOT NULL,"
    "  labels TEXT NOT NULL,"  # JSON array
    "  sprint_id TEXT REFERENCES sprints(id),"
    "  created_at TEXT NOT NULL,"
    "  started_at TEXT,"
    "  completed_at TEXT,"
    "  due_date TEXT)",
    "CREATE TABLE IF NOT EXISTS dependencies ("
    "  blocker_key TEXT NOT NULL REFERENCES stories(key),"
    "  blocked_key TEXT NOT NULL REFERENCES stories(key),"
    "  PRIMARY KEY (blocker_key, blocked_key))",
    "CREATE TABLE IF NOT EXISTS milestones ("
    "  id TEXT PRIMARY KEY,"
    "  name TEXT NOT NULL,"
    "  target_date TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS milestone_epics ("
    "  milestone_id TEXT NOT NULL REFERENCES milestones(id),"
    "  epic_key TEXT NOT NULL REFERENCES epics(key),"
    "  PRIMARY KEY (milestone_id, epic_key))",
    "CREATE TABLE IF NOT EXISTS history_events ("
    "  id INTEGER PRIMARY KEY,"
    "  entity_key TEXT NOT NULL,"
    "  event_type TEXT NOT NULL,"
    "  field TEXT,"
    "  old_value TEXT,"
    "  new_value TEXT,"
    "  actor_id TEXT NOT NULL,"
    "  occurred_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_history_entity"
    "  ON history_events(entity_key, occurred_at)",
    "CREATE INDEX IF NOT EXISTS idx_history_time ON history_events(occurred_at)",
    "CREATE INDEX IF NOT EXISTS idx_stories_epic ON stories(epic_key)",
    # Owner-reported remaining effort (RC1-706). Seeded from
    # remaining_fixtures today; RC1-707 proposals will update it, with every
    # change appended to history_events for audit.
    # reported_by is deliberately unconstrained: fixture reports carry team
    # ids, while applied proposals (RC1-707) record the approving app user,
    # who is not a team member. The DO's SQLite enforces foreign keys, so a
    # REFERENCES team(id) here would reject proposal applies (found live;
    # ensure_schema rebuilds pre-RC1-707 tables that still carry the FK).
    "CREATE TABLE IF NOT EXISTS remaining_reports ("
    "  story_key TEXT PRIMARY KEY REFERENCES stories(key),"
    "  remaining_minutes INTEGER NOT NULL,"
    "  reported_by TEXT NOT NULL,"
    "  reported_on TEXT NOT NULL)",
    # Owner-reported finish constraints (RC1-707): "this will not finish
    # before <date>". Persisted counterpart of the engine's finish_not_before
    # input; written only by applied proposals, each write audited.
    "CREATE TABLE IF NOT EXISTS finish_constraints ("
    "  story_key TEXT PRIMARY KEY REFERENCES stories(key),"
    "  not_before TEXT NOT NULL,"
    "  reported_by TEXT NOT NULL,"
    "  reported_on TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS scenarios ("
    "  id TEXT PRIMARY KEY,"
    "  name TEXT NOT NULL,"
    "  created_by TEXT NOT NULL,"
    "  created_at TEXT NOT NULL,"
    "  changes TEXT NOT NULL,"
    "  updated_by TEXT,"
    "  updated_at TEXT)",
    "CREATE TABLE IF NOT EXISTS proposals ("
    "  id TEXT PRIMARY KEY,"
    "  scenario_id TEXT REFERENCES scenarios(id),"
    "  title TEXT NOT NULL,"
    "  status TEXT NOT NULL,"
    "  created_by TEXT NOT NULL,"
    "  created_at TEXT NOT NULL,"
    "  decided_by TEXT,"
    "  decided_at TEXT,"
    "  changes TEXT NOT NULL,"
    "  impact TEXT NOT NULL,"
    "  base_revision INTEGER,"
    "  mutations TEXT,"
    "  apply_id TEXT,"
    "  snapshot TEXT,"
    "  apply_result TEXT,"
    "  applied_at TEXT,"
    "  decision_note TEXT)",
    # Idempotency keys for proposal creation (RC1-730): a retried request
    # with the same (key, actor) and payload hash returns the recorded
    # proposal; a different payload under the same key is a 409. Reset with
    # the rest of the data: a key must never point at a proposal from a
    # previous seed.
    "CREATE TABLE IF NOT EXISTS proposal_idempotency ("
    "  key TEXT NOT NULL,"
    "  actor_id TEXT NOT NULL,"
    "  request_hash TEXT NOT NULL,"
    "  proposal_id TEXT NOT NULL REFERENCES proposals(id),"
    "  PRIMARY KEY (key, actor_id))",
]

# Columns added to pre-RC1-707 databases. CREATE TABLE IF NOT EXISTS never
# alters an existing table, so ensure_schema() backfills these idempotently
# via PRAGMA table_info + ALTER TABLE ADD COLUMN (supported by both stdlib
# sqlite3 and the Durable Object's SQL storage).
COLUMN_MIGRATIONS = {
    "scenarios": [
        ("updated_by", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "proposals": [
        ("base_revision", "INTEGER"),
        ("mutations", "TEXT"),
        ("apply_id", "TEXT"),
        ("snapshot", "TEXT"),
        ("apply_result", "TEXT"),
        ("applied_at", "TEXT"),
        ("decision_note", "TEXT"),
    ],
}

DATA_TABLES = [
    "proposal_idempotency",
    "proposals",
    "scenarios",
    "history_events",
    "remaining_reports",
    "finish_constraints",
    "dependencies",
    "milestone_epics",
    "milestones",
    "stories",
    "epics",
    "sprint_capacity",
    "sprints",
    "team",
    "meta",
]


def ensure_schema(db):
    for statement in SCHEMA_STATEMENTS:
        db.exec(statement)
    for table, columns in COLUMN_MIGRATIONS.items():
        existing = {row["name"] for row in db.exec(f"PRAGMA table_info({table})")}
        for name, column_type in columns:
            if name not in existing:
                db.exec(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")
    # Pre-RC1-707 remaining_reports constrained reported_by to team(id); the
    # DO's SQLite enforces that, which would reject applied proposals
    # recording app users as reporters. Rebuild without the constraint.
    fk_rows = db.exec("PRAGMA foreign_key_list(remaining_reports)")
    if any(row["from"] == "reported_by" for row in fk_rows):
        db.exec(
            "CREATE TABLE remaining_reports_rebuilt ("
            "  story_key TEXT PRIMARY KEY REFERENCES stories(key),"
            "  remaining_minutes INTEGER NOT NULL,"
            "  reported_by TEXT NOT NULL,"
            "  reported_on TEXT NOT NULL)"
        )
        db.exec(
            "INSERT INTO remaining_reports_rebuilt"
            " SELECT story_key, remaining_minutes, reported_by, reported_on"
            " FROM remaining_reports"
        )
        db.exec("DROP TABLE remaining_reports")
        db.exec("ALTER TABLE remaining_reports_rebuilt RENAME TO remaining_reports")


# ---------------------------------------------------------------------------
# State revision
# ---------------------------------------------------------------------------
#
# A monotonically increasing counter over program state (stories, dates,
# estimates, remaining reports, finish constraints). Every applied change
# bumps it; proposals record the revision their impact was computed against
# and refuse to apply once it moves (RC1-707 stale-proposal rejection).


def get_revision(db):
    rows = db.exec("SELECT value FROM meta WHERE key = 'state_revision'")
    return json.loads(rows[0]["value"]) if rows else 0


def bump_revision(db):
    new = get_revision(db) + 1
    db.exec("DELETE FROM meta WHERE key = 'state_revision'")
    db.exec(
        "INSERT INTO meta (key, value) VALUES ('state_revision', ?)", json.dumps(new)
    )
    return new


def reset_data(db):
    """Delete all rows (schema stays). Returns per-table deleted flags."""
    for table in DATA_TABLES:
        db.exec(f"DELETE FROM {table}")
    return {"reset": True, "tables": list(DATA_TABLES)}


def seed(db, fixture):
    """Replace all program data with the given fixture dict.

    Idempotent: seeding the same fixture twice yields the same state. Inside
    the Durable Object this runs in one synchronous RPC call (no awaits), so
    callers never observe a half-seeded state.
    """
    ensure_schema(db)
    reset_data(db)

    for member in fixture["team"]:
        db.exec(
            "INSERT INTO team (id, name, role) VALUES (?, ?, ?)",
            member["id"],
            member["name"],
            member["role"],
        )
    for sprint in fixture["sprints"]:
        db.exec(
            "INSERT INTO sprints (id, name, starts_on, ends_on) VALUES (?, ?, ?, ?)",
            sprint["id"],
            sprint["name"],
            sprint["starts_on"],
            sprint["ends_on"],
        )
        for member_id, days in sprint["capacity"].items():
            db.exec(
                "INSERT INTO sprint_capacity (sprint_id, member_id, capacity_days)"
                " VALUES (?, ?, ?)",
                sprint["id"],
                member_id,
                days,
            )
    for epic in fixture["epics"]:
        db.exec(
            "INSERT INTO epics (key, name, goal, status, owner_id, target_date)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            epic["key"],
            epic["name"],
            epic["goal"],
            epic["status"],
            epic["owner"],
            epic["target_date"],
        )
    for story in fixture["stories"]:
        db.exec(
            "INSERT INTO stories (key, title, description, epic_key, assignee_id,"
            " status, estimate_days, priority, labels, sprint_id, created_at,"
            " started_at, completed_at, due_date)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            story["key"],
            story["title"],
            story["description"],
            story["epic_key"],
            story["assignee"],
            story["status"],
            story["estimate_days"],
            story["priority"],
            json.dumps(story["labels"]),
            story["sprint_id"],
            story["created_at"],
            story["started_at"],
            story["completed_at"],
            story["due_date"],
        )
    for edge in fixture["dependencies"]:
        db.exec(
            "INSERT INTO dependencies (blocker_key, blocked_key) VALUES (?, ?)",
            edge["blocker_key"],
            edge["blocked_key"],
        )
    for milestone in fixture["milestones"]:
        db.exec(
            "INSERT INTO milestones (id, name, target_date) VALUES (?, ?, ?)",
            milestone["id"],
            milestone["name"],
            milestone["target_date"],
        )
        for epic_key in milestone["epic_keys"]:
            db.exec(
                "INSERT INTO milestone_epics (milestone_id, epic_key) VALUES (?, ?)",
                milestone["id"],
                epic_key,
            )
    for event in fixture["history"]:
        db.exec(
            "INSERT INTO history_events (id, entity_key, event_type, field,"
            " old_value, new_value, actor_id, occurred_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            event["id"],
            event["entity_key"],
            event["event_type"],
            event["field"],
            event["old_value"],
            event["new_value"],
            event["actor"],
            event["occurred_at"],
        )

    meta = dict(fixture["meta"])
    meta["fixture_digest"] = program_fixtures.fixture_digest(fixture)
    # Fresh seed = revision 1. Seeding wipes scenarios and proposals too, so
    # no proposal can survive into a reseeded program with a reset counter.
    meta["state_revision"] = 1
    for key, value in meta.items():
        db.exec("INSERT INTO meta (key, value) VALUES (?, ?)", key, json.dumps(value))

    return {"seeded": True, **stats(db)}


def seed_remaining_report(db, report):
    """Replace all owner-reported remaining effort with the given report dict
    (remaining_fixtures.generate_remaining_report shape). Run after seed():
    seed() resets every data table, this one included. Idempotent."""
    ensure_schema(db)
    db.exec("DELETE FROM remaining_reports")
    for row in report["reports"]:
        db.exec(
            "INSERT INTO remaining_reports"
            " (story_key, remaining_minutes, reported_by, reported_on)"
            " VALUES (?, ?, ?, ?)",
            row["story_key"],
            row["remaining_minutes"],
            row["reported_by"],
            row["reported_on"],
        )
    digest = program_fixtures.fixture_digest(report)
    db.exec("DELETE FROM meta WHERE key = 'remaining_report_digest'")
    db.exec(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        "remaining_report_digest",
        json.dumps(digest),
    )
    return {
        "seeded_remaining_reports": len(report["reports"]),
        "remaining_report_digest": digest,
    }


def remaining_reports(db):
    """Owner-reported remaining effort, keyed by story."""
    return db.exec(
        "SELECT story_key, remaining_minutes, reported_by, reported_on"
        " FROM remaining_reports ORDER BY story_key"
    )


def stats(db):
    counts = {}
    for table in DATA_TABLES:
        counts[table] = db.exec(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
    return {"counts": counts, "meta": get_meta(db)}


def get_meta(db):
    rows = db.exec("SELECT key, value FROM meta")
    return {row["key"]: json.loads(row["value"]) for row in rows}


# ---------------------------------------------------------------------------
# Entity lookup
# ---------------------------------------------------------------------------


def get_entity(db, key):
    """Look up any entity by its key/id. Returns a typed payload or None."""
    story = _story_rows(db, "s.key = ?", key)
    if story:
        return _story_payload(db, story[0])
    epic = db.exec(
        "SELECT e.*, t.name AS owner_name FROM epics e"
        " LEFT JOIN team t ON t.id = e.owner_id WHERE e.key = ?",
        key,
    )
    if epic:
        return _epic_payload(db, epic[0])
    milestone = db.exec("SELECT * FROM milestones WHERE id = ?", key)
    if milestone:
        return _milestone_payload(db, milestone[0])
    sprint = db.exec("SELECT * FROM sprints WHERE id = ?", key)
    if sprint:
        return _sprint_payload(db, sprint[0])
    member = db.exec("SELECT * FROM team WHERE id = ?", key)
    if member:
        return _member_payload(db, member[0])
    return None


def _story_rows(db, where, *params):
    return db.exec(
        "SELECT s.*, t.name AS assignee_name, e.name AS epic_name"
        " FROM stories s"
        " LEFT JOIN team t ON t.id = s.assignee_id"
        " LEFT JOIN epics e ON e.key = s.epic_key"
        f" WHERE {where}",
        *params,
    )


def _story_payload(db, row):
    payload = {"kind": "story", **row}
    payload["labels"] = json.loads(row["labels"])
    payload["direct_blockers"] = db.exec(
        "SELECT s.key, s.title, s.status FROM dependencies d"
        " JOIN stories s ON s.key = d.blocker_key"
        " WHERE d.blocked_key = ? ORDER BY s.key",
        row["key"],
    )
    payload["direct_dependents"] = db.exec(
        "SELECT s.key, s.title, s.status FROM dependencies d"
        " JOIN stories s ON s.key = d.blocked_key"
        " WHERE d.blocker_key = ? ORDER BY s.key",
        row["key"],
    )
    return payload


def _epic_payload(db, row):
    stories = db.exec(
        "SELECT key, title, status, estimate_days, assignee_id, due_date"
        " FROM stories WHERE epic_key = ? ORDER BY key",
        row["key"],
    )
    status_counts = {status: 0 for status in STORY_STATUSES}
    for story in stories:
        status_counts[story["status"]] += 1
    total = len(stories)
    done = status_counts["done"]
    milestones = db.exec(
        "SELECT m.id, m.name, m.target_date FROM milestone_epics me"
        " JOIN milestones m ON m.id = me.milestone_id"
        " WHERE me.epic_key = ? ORDER BY m.target_date",
        row["key"],
    )
    return {
        "kind": "epic",
        **row,
        "milestones": milestones,
        "rollup": {
            "stories_total": total,
            "status_counts": status_counts,
            "percent_complete": round(100.0 * done / total, 1) if total else 0.0,
            "estimate_days_total": sum(
                s["estimate_days"] for s in stories if s["estimate_days"] is not None
            ),
            "estimate_days_done": sum(
                s["estimate_days"]
                for s in stories
                if s["estimate_days"] is not None and s["status"] == "done"
            ),
            "unestimated_count": sum(
                1 for s in stories if s["estimate_days"] is None
            ),
        },
        "stories": stories,
    }


def _milestone_payload(db, row):
    epics = db.exec(
        "SELECT e.key, e.name, e.status FROM milestone_epics me"
        " JOIN epics e ON e.key = me.epic_key WHERE me.milestone_id = ?"
        " ORDER BY e.key",
        row["id"],
    )
    return {"kind": "milestone", **row, "epics": epics}


def _sprint_payload(db, row):
    capacity = db.exec(
        "SELECT sc.member_id, t.name, sc.capacity_days FROM sprint_capacity sc"
        " JOIN team t ON t.id = sc.member_id WHERE sc.sprint_id = ?"
        " ORDER BY sc.member_id",
        row["id"],
    )
    stories = db.exec(
        "SELECT key, title, status, estimate_days, assignee_id"
        " FROM stories WHERE sprint_id = ? ORDER BY key",
        row["id"],
    )
    return {"kind": "sprint", **row, "capacity": capacity, "stories": stories}


def _member_payload(db, row):
    stories = db.exec(
        "SELECT key, title, status, estimate_days, sprint_id"
        " FROM stories WHERE assignee_id = ? ORDER BY key",
        row["id"],
    )
    return {"kind": "team_member", **row, "stories": stories}


# ---------------------------------------------------------------------------
# Fuzzy search
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "a", "an", "and", "about", "for", "in", "is", "it", "of", "on", "or",
    "that", "the", "this", "to", "what", "which", "who", "whom", "with",
    "story", "ticket", "epic", "owns", "owner",
}


def _tokens(text):
    cleaned = "".join(c.lower() if c.isalnum() else " " for c in text)
    return [t for t in cleaned.split() if t and t not in _STOPWORDS]


def _score_candidate(query_tokens, raw_query, fields):
    """fields: list of [text, weight]. Token hits score weight; near-miss
    tokens (typos) score 0.7 * weight via difflib; the best whole-field
    similarity adds a small tiebreaker."""
    score = 0.0
    matched = []
    for text, weight in fields:
        if not text:
            continue
        lowered = text.lower()
        words = _tokens(text)
        field_hit = False
        for token in query_tokens:
            if token in lowered:
                score += weight
                field_hit = True
            elif difflib.get_close_matches(token, words, n=1, cutoff=0.8):
                score += 0.7 * weight
                field_hit = True
        if field_hit:
            matched.append(text if len(text) <= 40 else text[:37] + "...")
        score += weight * 0.3 * difflib.SequenceMatcher(
            None, raw_query.lower(), lowered
        ).ratio()
    return score, matched


def search(db, query, limit=10):
    """Fuzzy text search over stories and epics: exact key match first, then
    token/similarity scoring over title, labels, assignee, description."""
    query = (query or "").strip()
    if not query:
        return []
    exact = get_entity(db, query.upper())
    if exact is not None and exact["kind"] in ("story", "epic"):
        return [
            {
                "kind": exact["kind"],
                "key": exact["key"],
                "title": exact.get("title") or exact.get("name"),
                "status": exact["status"],
                "score": 100.0,
                "matched": ["key"],
            }
        ]

    query_tokens = _tokens(query)
    if not query_tokens:
        return []

    results = []
    for row in _story_rows(db, "1 = 1"):
        labels = " ".join(json.loads(row["labels"]))
        score, matched = _score_candidate(
            query_tokens,
            query,
            [
                [row["key"], 5.0],
                [row["title"], 3.0],
                [labels, 2.0],
                [row["assignee_name"] or "", 2.0],
                [row["epic_name"] or "", 1.0],
                [row["description"], 1.0],
            ],
        )
        if score >= 2.0:
            results.append(
                {
                    "kind": "story",
                    "key": row["key"],
                    "title": row["title"],
                    "status": row["status"],
                    "assignee": row["assignee_id"],
                    "epic_key": row["epic_key"],
                    "score": round(score, 2),
                    "matched": matched,
                }
            )
    epic_rows = db.exec(
        "SELECT e.*, t.name AS owner_name FROM epics e"
        " LEFT JOIN team t ON t.id = e.owner_id"
    )
    for row in epic_rows:
        score, matched = _score_candidate(
            query_tokens,
            query,
            [[row["key"], 5.0], [row["name"], 3.0], [row["goal"], 1.0]],
        )
        if score >= 2.0:
            results.append(
                {
                    "kind": "epic",
                    "key": row["key"],
                    "title": row["name"],
                    "status": row["status"],
                    "owner": row["owner_id"],
                    "score": round(score, 2),
                    "matched": matched,
                }
            )
    results.sort(key=lambda r: (-r["score"], r["key"]))
    return results[:limit]


# ---------------------------------------------------------------------------
# Dependency traversal
# ---------------------------------------------------------------------------


def dependencies(db, key, direction="both", transitive=True):
    """Dependency graph around a story, in either or both directions.

    direction: "blockers" (what must finish before this), "dependents"
    (what waits on this), or "both". With transitive=False only direct
    edges are returned. Nodes carry their BFS depth from the root.
    """
    if not db.exec("SELECT key FROM stories WHERE key = ?", key):
        return None
    result = {"key": key, "direction": direction, "transitive": transitive}
    if direction in ("blockers", "both"):
        result["blockers"] = _traverse(db, key, upstream=True, transitive=transitive)
    if direction in ("dependents", "both"):
        result["dependents"] = _traverse(db, key, upstream=False, transitive=transitive)
    return result


def _traverse(db, root, upstream, transitive):
    if upstream:
        query = (
            "SELECT d.blocker_key AS next_key, s.title, s.status, s.assignee_id,"
            " s.epic_key, s.due_date FROM dependencies d"
            " JOIN stories s ON s.key = d.blocker_key WHERE d.blocked_key = ?"
            " ORDER BY d.blocker_key"
        )
    else:
        query = (
            "SELECT d.blocked_key AS next_key, s.title, s.status, s.assignee_id,"
            " s.epic_key, s.due_date FROM dependencies d"
            " JOIN stories s ON s.key = d.blocked_key WHERE d.blocker_key = ?"
            " ORDER BY d.blocked_key"
        )
    nodes = {}
    edges = []
    frontier = [root]
    depth = 0
    visited = {root}
    while frontier:
        depth += 1
        next_frontier = []
        for current in frontier:
            for row in db.exec(query, current):
                neighbor = row["next_key"]
                if upstream:
                    edges.append({"blocker_key": neighbor, "blocked_key": current})
                else:
                    edges.append({"blocker_key": current, "blocked_key": neighbor})
                if neighbor not in visited:
                    visited.add(neighbor)
                    nodes[neighbor] = {
                        "key": neighbor,
                        "title": row["title"],
                        "status": row["status"],
                        "assignee": row["assignee_id"],
                        "epic_key": row["epic_key"],
                        "due_date": row["due_date"],
                        "depth": depth,
                    }
                    next_frontier.append(neighbor)
        if not transitive:
            break
        frontier = next_frontier
    node_list = sorted(nodes.values(), key=lambda n: (n["depth"], n["key"]))
    return {
        "nodes": node_list,
        "edges": edges,
        "unresolved": sorted(
            n["key"] for n in node_list if n["status"] != "done"
        ),
    }


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


def history(
    db,
    entity_key=None,
    event_type=None,
    actor=None,
    since=None,
    until=None,
    limit=100,
    entity_keys=None,
):
    """History events, newest first. since/until filter occurred_at (ISO
    prefixes compare correctly against the stored UTC timestamps).
    entity_keys restricts to a set of entities (a sprint's stories)."""
    where = []
    params = []
    if entity_key:
        where.append("h.entity_key = ?")
        params.append(entity_key)
    if entity_keys is not None:
        if not entity_keys:
            return []
        where.append(
            "h.entity_key IN (" + ", ".join("?" for _ in entity_keys) + ")"
        )
        params.extend(entity_keys)
    if event_type:
        where.append("h.event_type = ?")
        params.append(event_type)
    if actor:
        where.append("h.actor_id = ?")
        params.append(actor)
    if since:
        where.append("h.occurred_at >= ?")
        params.append(since)
    if until:
        where.append("h.occurred_at <= ?")
        params.append(until)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit), 500))
    rows = db.exec(
        "SELECT h.*, t.name AS actor_name FROM history_events h"
        " LEFT JOIN team t ON t.id = h.actor_id"
        f"{clause} ORDER BY h.occurred_at DESC, h.id DESC LIMIT {limit}",
        *params,
    )
    return rows
