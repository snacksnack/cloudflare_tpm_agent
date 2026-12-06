"""Deterministic synthetic program fixtures for the Program Copilot (RC1-705).

Pure Python, no Cloudflare/Workers imports: the generator runs identically
inside the Worker, under pytest, and from scripts/seed.py. The output is a
plain dict of dicts/lists/scalars (JSON- and Workers-RPC-safe; no tuples).

Determinism contract: generate_program(seed, reference_date) is a pure
function. The same (seed, reference_date) always yields byte-identical
canonical JSON (see canonical_json). All randomness flows through a single
random.Random(seed); every date is an offset from reference_date; nothing
reads the wall clock.

The generator knows nothing about storage. Sinks (fixture_sinks.py) consume
the returned dict: today a Durable Object store sink, later a jira-create
sink against the Atlassian REST API.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta
from random import Random

DEFAULT_SEED = 7
DEFAULT_REFERENCE_DATE = "2026-12-01"

PROGRAM_NAME = "Fleet Reliability Program"
PROJECT_KEY = "PC"
STORY_KEY_START = 10  # stories are PC-10.., epics PC-1..PC-5

# Sprints are 14-day windows anchored on a fixed Monday, so sprint boundaries
# depend only on reference_date, never on the wall clock.
SPRINT_ANCHOR = date(2026, 1, 5)
SPRINT_DAYS = 14
SPRINT_END_OFFSET = 11  # second Friday of the window
# Three past sprints, the current one, and seven future ones: the calendar
# runs past the latest milestone target so no forecast hits its edge.
SPRINT_OFFSETS = list(range(-3, 8))

STORY_STATUSES = ["backlog", "in_progress", "blocked", "in_review", "done"]

TEAM = [
    {"id": "sofia", "name": "Sofia Marino", "role": "tpm"},
    {"id": "priya", "name": "Priya Raman", "role": "engineer"},
    {"id": "marcus", "name": "Marcus Webb", "role": "engineer"},
    {"id": "elena", "name": "Elena Sokolova", "role": "engineer"},
    {"id": "dev", "name": "Dev Patel", "role": "engineer"},
    {"id": "jonah", "name": "Jonah Kim", "role": "sre"},
]

# Per-sprint capacity in days. Engineers get a jittered 7-9; the TPM and the
# partially-allocated SRE are fixed.
FIXED_CAPACITY = {"tpm": 2, "sre": 6}
ENGINEER_CAPACITY_CHOICES = [7, 8, 8, 9]

EPICS = [
    {
        "key": "PC-1",
        "name": "Fleet Telemetry",
        "goal": "Every device in the fleet reports validated, versioned telemetry "
        "through one pipeline that dashboards and alerts can trust.",
        "owner": "priya",
        "target_offset": 45,
    },
    {
        "key": "PC-2",
        "name": "Edge Rate Limiting",
        "goal": "Protect the ingest path with explicit, configurable rate limits "
        "that degrade bursts gracefully instead of toppling the pipeline.",
        "owner": "marcus",
        "target_offset": 91,
    },
    {
        "key": "PC-3",
        "name": "Alerting & On-Call",
        "goal": "Fleet health problems page the right people quickly, with low "
        "false-page rates and clear escalation.",
        "owner": "elena",
        "target_offset": 91,
    },
    {
        "key": "PC-4",
        "name": "Capacity Insights Dashboard",
        "goal": "Capacity questions (utilization, headroom, exhaustion dates) are "
        "answered from one dashboard instead of ad hoc queries.",
        "owner": "dev",
        "target_offset": 91,
    },
    {
        "key": "PC-5",
        "name": "Data Retention & Compliance",
        "goal": "Telemetry retention matches the agreed policy matrix, enforced "
        "and evidenced for the January audit.",
        "owner": "jonah",
        "target_offset": 44,
    },
]

MILESTONES = [
    {
        "id": "telemetry-ga",
        "name": "Telemetry GA",
        "target_offset": 45,
        "epic_keys": ["PC-1"],
    },
    {
        "id": "march-launch",
        "name": "March Launch",
        "target_offset": 91,
        "epic_keys": ["PC-2", "PC-3", "PC-4"],
    },
    {
        "id": "compliance-audit",
        "name": "Compliance Audit",
        "target_offset": 44,
        "epic_keys": ["PC-5"],
    },
]

# Story catalog. Keys are assigned sequentially from STORY_KEY_START in list
# order, so position is meaningful: index 13 is PC-23, the in-progress
# adaptive rate limiting story the PRD's C2/C3 examples point at.
# sprint: offset relative to the current sprint, or None for unscheduled.
# flags: "stale" (in-progress with no recent activity), "overdue" (due date
# before the reference date, slipped once) - the C9 data-quality seeds.
STORIES = [
    # --- PC-1 Fleet Telemetry (PC-10..PC-18) ---
    {
        "epic": "PC-1",
        "title": "Telemetry event schema v1",
        "description": "Define the versioned event envelope for fleet telemetry: "
        "required fields, units, and compatibility rules for every metric the "
        "edge agents emit.",
        "status": "done",
        "assignee": "priya",
        "estimate": 3,
        "priority": "P1",
        "labels": ["telemetry", "schema"],
        "sprint": -3,
    },
    {
        "epic": "PC-1",
        "title": "Schema registry service",
        "description": "Stand up the registry that stores and validates telemetry "
        "schemas so producers and consumers negotiate versions instead of "
        "breaking each other.",
        "status": "done",
        "assignee": "priya",
        "estimate": 5,
        "priority": "P1",
        "labels": ["telemetry", "schema", "service"],
        "sprint": -3,
    },
    {
        "epic": "PC-1",
        "title": "Edge collector agent rollout",
        "description": "Package and roll the collector agent out to the fleet in "
        "waves, with health reporting and automatic rollback on crash-loop.",
        "status": "done",
        "assignee": "jonah",
        "estimate": 5,
        "priority": "P1",
        "labels": ["telemetry", "rollout"],
        "sprint": -2,
    },
    {
        "epic": "PC-1",
        "title": "Ingest gateway skeleton",
        "description": "HTTP ingest endpoint terminating agent connections: "
        "authentication, batching, and dead-letter handling, no business "
        "logic yet.",
        "status": "done",
        "assignee": "marcus",
        "estimate": 3,
        "priority": "P2",
        "labels": ["telemetry", "ingest"],
        "sprint": -2,
    },
    {
        "epic": "PC-1",
        "title": "Streaming ingest pipeline",
        "description": "Wire the gateway into the streaming pipeline that "
        "validates events against the registry, enriches them with fleet "
        "metadata, and lands them in the telemetry store.",
        "status": "done",
        "assignee": "dev",
        "original_assignee": "elena",  # reassigned mid-build; see history
        "estimate": 8,
        "initial_estimate": 5,  # grew mid-build when DLQ replay landed in scope
        "changes": [
            {"offset": -18, "event_type": "estimate_changed", "field": "estimate_days",
             "old": "5", "new": "8", "actor": "dev"},
        ],
        "priority": "P0",
        "labels": ["telemetry", "ingest", "pipeline"],
        "sprint": -1,
    },
    {
        "epic": "PC-1",
        "title": "Backfill historical fleet metrics",
        "description": "Replay ninety days of historical metrics through the new "
        "pipeline so dashboards and alerts have baselines from day one.",
        "status": "in_review",
        "assignee": "dev",
        "estimate": 4,
        "priority": "P2",
        "labels": ["telemetry", "migration"],
        "sprint": 0,
    },
    {
        "epic": "PC-1",
        "title": "Compression for cold telemetry storage",
        "description": "Move telemetry older than thirty days to a compressed "
        "columnar layout to cut storage cost without losing query ability.",
        "status": "in_progress",
        "assignee": "elena",
        "estimate": 5,
        "priority": "P2",
        "labels": ["telemetry", "storage", "cost"],
        "sprint": 0,
        "flags": ["stale"],
    },
    {
        "epic": "PC-1",
        "title": "Per-tenant ingest quotas",
        "description": "Enforce per-tenant event quotas at the gateway with clear "
        "429 responses and quota headers.",
        "status": "backlog",
        "assignee": "priya",
        "estimate": 3,
        "priority": "P2",
        "labels": ["ingest", "limits"],
        "sprint": 1,
    },
    {
        "epic": "PC-1",
        "title": "Telemetry sampling controls",
        "description": "Dynamic sampling rates per event class so high-volume, "
        "low-value events can be downsampled without a deploy.",
        "status": "backlog",
        "assignee": "priya",
        "estimate": 2,
        "priority": "P3",
        "labels": ["telemetry", "cost"],
        "sprint": 1,
    },
    # --- PC-2 Edge Rate Limiting (PC-19..PC-24) ---
    {
        "epic": "PC-2",
        "title": "Rate limit policy design",
        "description": "Decide the limiter policy surface: scopes (tenant, "
        "device, endpoint), defaults, override workflow, and how limits are "
        "communicated to clients.",
        "status": "done",
        "assignee": "marcus",
        "estimate": 2,
        "priority": "P1",
        "labels": ["rate-limiting", "design"],
        "sprint": -1,
    },
    {
        "epic": "PC-2",
        "title": "Token bucket limiter library",
        "description": "Shared token-bucket implementation with burst support and "
        "clock-skew tolerance, usable from the gateway and the alert engine.",
        "status": "done",
        "assignee": "marcus",
        "estimate": 5,
        "priority": "P1",
        "labels": ["rate-limiting", "library"],
        "sprint": -1,
    },
    {
        "epic": "PC-2",
        "title": "Limiter configuration API",
        "description": "CRUD API for rate limit policies with validation against "
        "the design's scopes and an audit trail for every change.",
        "status": "in_review",
        "assignee": "priya",
        "estimate": 3,
        # Review rework: Marcus sends it back once, Priya resubmits.
        "dates": {"started": -8, "review": -7, "returned": -6, "rereview": -1},
        "reviewer": "marcus",
        "priority": "P2",
        "labels": ["rate-limiting", "api"],
        "sprint": 0,
    },
    {
        "epic": "PC-2",
        "title": "Rate limit metrics and dashboards",
        "description": "Emit limiter decisions as metrics and build the dashboard "
        "showing throttle rates by tenant and endpoint.",
        "status": "in_progress",
        "assignee": "jonah",
        "estimate": 3,
        "priority": "P2",
        "labels": ["rate-limiting", "observability"],
        "sprint": 0,
    },
    {
        "epic": "PC-2",
        "title": "Adaptive rate limiting for the ingest API",
        "description": "Adjust ingest rate limits automatically from downstream "
        "pipeline backpressure so bursts degrade gracefully instead of "
        "toppling the pipeline.",
        "status": "in_progress",
        "assignee": "marcus",
        "estimate": 5,
        "changes": [  # P0 first targeted for Monday, slipped to sprint end
            {"offset": -6, "event_type": "due_date_changed", "field": "due_date",
             "old": "2026-11-30", "new": "2026-12-04", "actor": "marcus"},
        ],
        "priority": "P0",
        "labels": ["rate-limiting", "ingest", "adaptive"],
        "sprint": 0,
    },
    {
        "epic": "PC-2",
        "title": "Shadow-mode rollout of adaptive limits",
        "description": "Run the adaptive limiter in shadow mode against "
        "production traffic and compare its would-be decisions with the "
        "static limits before enforcement.",
        "status": "backlog",
        "assignee": "marcus",
        "estimate": 3,
        "priority": "P1",
        "labels": ["rate-limiting", "rollout"],
        "sprint": 1,
    },
    # --- PC-3 Alerting & On-Call (PC-25..PC-31) ---
    {
        "epic": "PC-3",
        "title": "Alert rule DSL",
        "description": "Small declarative language for alert rules: thresholds, "
        "durations, and label selectors, parsed and validated at save time.",
        "status": "done",
        "assignee": "elena",
        "estimate": 5,
        "priority": "P1",
        "labels": ["alerting", "dsl"],
        "sprint": -1,
    },
    {
        "epic": "PC-3",
        "title": "Alert evaluation engine",
        "description": "Evaluate alert rules continuously over the telemetry "
        "stream with deduplication and flap suppression.",
        "status": "in_progress",
        "assignee": "marcus",
        "estimate": 5,
        "initial_estimate": 3,  # re-estimated mid-sprint: the overload's cause
        "changes": [
            {"offset": -1, "event_type": "estimate_changed", "field": "estimate_days",
             "old": "3", "new": "5", "actor": "marcus"},
        ],
        "priority": "P0",
        "labels": ["alerting", "engine"],
        "sprint": 0,
    },
    {
        "epic": "PC-3",
        "title": "Threshold tuning for fleet health alerts",
        "description": "Tune the default fleet health alert thresholds against "
        "the backfilled baselines to cut false pages before GA.",
        "status": "in_progress",
        "assignee": "marcus",
        "estimate": 3,
        "priority": "P1",
        "labels": ["alerting", "quality"],
        "sprint": 0,
        "flags": ["overdue"],
    },
    {
        "epic": "PC-3",
        "title": "Alert routing to notification channels",
        "description": "Route fired alerts to the right channel by team "
        "ownership and severity, with per-route quiet hours.",
        "status": "blocked",
        "assignee": "dev",
        "estimate": 5,
        "priority": "P1",
        "labels": ["alerting", "routing"],
        "sprint": 0,
    },
    {
        "epic": "PC-3",
        "title": "Notification channel integrations",
        "description": "Email and webhook channel senders with delivery retries "
        "and bounce handling.",
        "status": "backlog",
        "assignee": "dev",
        "estimate": 4,
        "priority": "P2",
        "labels": ["alerting", "integrations"],
        "sprint": 1,
    },
    {
        "epic": "PC-3",
        "title": "On-call escalation policies",
        "description": "Escalation chains for unacknowledged pages: delays, "
        "fallbacks, and handoff between rotations.",
        "status": "backlog",
        "assignee": "jonah",
        "estimate": 5,
        "priority": "P1",
        "labels": ["alerting", "on-call"],
        "sprint": 1,
    },
    {
        "epic": "PC-3",
        "title": "Alert fatigue report",
        "description": "Weekly report of the noisiest alerts and acknowledgement "
        "times so teams can prune rules that page without action.",
        "status": "backlog",
        "assignee": "elena",
        "estimate": 2,
        "priority": "P3",
        "labels": ["alerting", "quality"],
        "sprint": None,
    },
    # --- PC-4 Capacity Insights Dashboard (PC-32..PC-36) ---
    {
        "epic": "PC-4",
        "title": "Capacity insights data model",
        "description": "Define the rollup tables behind capacity insights: "
        "utilization by fleet segment, headroom, and growth deltas.",
        "status": "in_progress",
        "assignee": "dev",
        "estimate": None,  # seeded imperfection: in progress, never estimated
        "priority": "P2",
        "labels": ["capacity", "data-model"],
        "sprint": 0,
    },
    {
        "epic": "PC-4",
        "title": "Utilization rollup jobs",
        "description": "Scheduled jobs that aggregate raw telemetry into the "
        "capacity rollups with late-data handling.",
        "status": "backlog",
        "assignee": None,
        "estimate": None,
        "priority": "P2",
        "labels": ["capacity", "batch"],
        "sprint": None,
    },
    {
        "epic": "PC-4",
        "title": "Capacity dashboard UI",
        "description": "Dashboard views for utilization, headroom, and trend "
        "lines with drill-down from fleet to device group.",
        "status": "backlog",
        "assignee": "elena",
        "estimate": 8,
        "priority": "P2",
        "labels": ["capacity", "ui"],
        "sprint": 2,
    },
    {
        "epic": "PC-4",
        "title": "Forecasting model for fleet growth",
        "description": "Project capacity exhaustion dates from growth trends; "
        "starts simple (linear fit) with an interface for better models later.",
        "status": "backlog",
        "assignee": "dev",
        "estimate": 8,
        "priority": "P3",
        "labels": ["capacity", "forecasting"],
        "sprint": None,
    },
    {
        "epic": "PC-4",
        "title": "Export capacity reports to CSV",
        "description": "One-click CSV export of any capacity view for planning "
        "spreadsheets.",
        "status": "backlog",
        "assignee": "dev",
        "estimate": None,
        "priority": "P3",
        "labels": ["capacity", "export"],
        "sprint": None,
    },
    # --- PC-5 Data Retention & Compliance (PC-37..PC-42) ---
    {
        "epic": "PC-5",
        "title": "Retention policy matrix",
        "description": "Agree the retention period per data class with legal and "
        "security, and record the matrix as config the enforcement job reads.",
        "status": "backlog",
        "assignee": "sofia",
        "estimate": 3,
        "priority": "P1",
        "labels": ["compliance", "policy"],
        "sprint": 1,
    },
    {
        "epic": "PC-5",
        "title": "TTL enforcement in telemetry store",
        "description": "Enforce the retention matrix in the telemetry store with "
        "verifiable deletion and a dry-run mode.",
        "status": "backlog",
        "assignee": "elena",
        "estimate": 5,
        "priority": "P1",
        "labels": ["compliance", "storage"],
        "sprint": 2,
    },
    {
        "epic": "PC-5",
        "title": "Right-to-erasure workflow",
        "description": "Operator workflow for erasure requests: locate a "
        "subject's data across stores, delete it, and produce an evidence "
        "record.",
        "status": "backlog",
        "assignee": "jonah",
        "estimate": 5,
        "priority": "P2",
        "labels": ["compliance", "privacy"],
        "sprint": None,
    },
    {
        "epic": "PC-5",
        "title": "Audit log for data access",
        "description": "Append-only log of who queried which telemetry data, "
        "retained per the compliance matrix.",
        "status": "backlog",
        "assignee": "jonah",
        "estimate": 4,
        "priority": "P2",
        "labels": ["compliance", "audit"],
        "sprint": 2,
    },
    {
        "epic": "PC-5",
        "title": "Compliance evidence export",
        "description": "Bundle retention and audit evidence into the format the "
        "January audit expects.",
        "status": "backlog",
        "assignee": "elena",
        "estimate": 3,
        "priority": "P2",
        "labels": ["compliance", "audit"],
        "sprint": None,
    },
    {
        "epic": "PC-5",
        "title": "Retention dry-run on staging fleet",
        "description": "Run TTL enforcement in dry-run against staging and "
        "reconcile the would-delete set with the policy matrix.",
        "status": "backlog",
        "assignee": "jonah",
        "estimate": 3,
        "initial_estimate": 2,
        "changes": [
            {"offset": -1, "event_type": "estimate_changed", "field": "estimate_days",
             "old": "2", "new": "3", "actor": "jonah"},
        ],
        "priority": "P2",
        "labels": ["compliance", "validation"],
        "sprint": None,
    },
    # --- Unplanned work (RC1-735): appended so earlier keys never shift ---
    {
        "epic": "PC-1",
        "title": "Hotfix: ingest gateway rejects batches over 1 MB",
        "description": "Agents on the newest firmware batch more aggressively and "
        "the gateway's request limit rejects their uploads; raise the limit "
        "and split oversize batches instead of dropping them.",
        "status": "done",
        "assignee": "jonah",
        "estimate": 1,
        "priority": "P1",
        "labels": ["telemetry", "ingest", "hotfix"],
        "sprint": 0,
        "unplanned": True,
        "dates": {"created": -7, "started": -7, "review": -6, "done": -1},
    },
]

# Dependency edges as [blocker_key, blocked_key]. Includes cross-epic links
# (PC-1 -> PC-2/PC-3/PC-4/PC-5) and one long transitive chain:
# PC-10 -> PC-11 -> PC-14 -> PC-26 -> PC-28 -> PC-30.
DEPENDENCY_EDGES = [
    ["PC-10", "PC-11"],  # schema before registry
    ["PC-11", "PC-14"],  # registry before pipeline
    ["PC-13", "PC-14"],  # gateway before pipeline
    ["PC-14", "PC-15"],  # pipeline before backfill
    ["PC-14", "PC-23"],  # pipeline backpressure feeds adaptive limits (cross-epic)
    ["PC-14", "PC-26"],  # pipeline before alert engine (cross-epic)
    ["PC-14", "PC-32"],  # pipeline before capacity data model (cross-epic)
    ["PC-19", "PC-20"],  # design before library
    ["PC-20", "PC-21"],  # library before config API
    ["PC-20", "PC-23"],  # library before adaptive limiter
    ["PC-21", "PC-24"],  # config API before shadow rollout
    ["PC-23", "PC-24"],  # adaptive limiter before shadow rollout
    ["PC-22", "PC-27"],  # limiter metrics before threshold tuning (cross-epic)
    ["PC-25", "PC-26"],  # DSL before engine
    ["PC-26", "PC-28"],  # engine before routing (PC-28 is blocked on this today)
    ["PC-28", "PC-29"],  # routing before channel integrations
    ["PC-28", "PC-30"],  # routing before escalation policies
    ["PC-32", "PC-34"],  # data model before dashboard UI
    ["PC-32", "PC-35"],  # data model before forecasting
    ["PC-11", "PC-16"],  # registry schema versions define the columnar layout
    ["PC-11", "PC-38"],  # registry metadata drives TTL enforcement (cross-epic)
    ["PC-37", "PC-38"],  # policy matrix before TTL enforcement
    ["PC-37", "PC-39"],  # policy matrix before erasure workflow
    ["PC-38", "PC-42"],  # TTL enforcement before the staging dry-run
]


def _story_key(index):
    return f"{PROJECT_KEY}-{STORY_KEY_START + index}"


def _sprint_index(reference):
    return (reference - SPRINT_ANCHOR).days // SPRINT_DAYS


def _sprint_window(reference, offset):
    idx = _sprint_index(reference) + offset
    start = SPRINT_ANCHOR + timedelta(days=idx * SPRINT_DAYS)
    return idx, start, start + timedelta(days=SPRINT_END_OFFSET)


def _next_weekday(day):
    """The given day if it is Monday-Friday, else the following Monday."""
    while day.weekday() >= 5:
        day = day + timedelta(days=1)
    return day


class _Clock:
    """Per-story event clock: plausible business-hours timestamps that only
    move forward, so a story's history is always internally ordered. Weekend
    days roll to the following Monday: nobody files or closes work on a
    Saturday in this program, matching the engine's weekday calendar."""

    def __init__(self, rng):
        self.rng = rng
        self.current = None

    def at(self, day):
        day = _next_weekday(day)
        candidate = datetime(
            day.year, day.month, day.day, self.rng.randint(9, 16), self.rng.randint(0, 59)
        )
        if self.current is not None and candidate <= self.current:
            candidate = self.current + timedelta(minutes=self.rng.randint(30, 90))
        self.current = candidate
        return candidate.strftime("%Y-%m-%dT%H:%M:00Z")


def _generate_story(index, spec, reference, rng, events, epic_owner, blocker_done):
    """blocker_done: completion dates of this story's finished blockers. Work
    never starts before a finished blocker closed (unfinished blockers are
    the deliberate started-early cases the engine records as assumptions)."""
    key = _story_key(index)
    flags = spec.get("flags", [])
    sprint_off = spec["sprint"]
    if sprint_off is not None:
        sprint_idx, s_start, s_end = _sprint_window(reference, sprint_off)
        sprint_id = f"sprint-{sprint_idx}"
        if "stale" in flags:
            # Carried-over story: created well before it went quiet.
            created_day = reference - timedelta(days=30)
        else:
            created_day = s_start - timedelta(days=rng.randint(3, 9))
        # Future-sprint stories were still created in the past.
        created_day = min(created_day, reference - timedelta(days=1))
        due_date = s_end.isoformat()
    else:
        sprint_id = None
        created_day = reference - timedelta(days=rng.randint(5, 20))
        s_start = s_end = None
        due_date = None

    # Hand-picked dates (RC1-735), as day offsets from the reference date.
    # They replace the generated day for that step; never random.
    dates = {k: reference + timedelta(days=v) for k, v in spec.get("dates", {}).items()}
    if "created" in dates:
        created_day = dates["created"]

    actor_for_work = spec["assignee"] or epic_owner
    clock = _Clock(rng)
    created_at = clock.at(created_day)
    events.append(
        {
            "entity_key": key,
            "event_type": "created",
            "field": "status",
            "old_value": None,
            "new_value": "backlog",
            "actor": "sofia",
            "occurred_at": created_at,
        }
    )
    if spec.get("unplanned"):
        # Unplanned work pulled into the running sprint the day it was filed.
        events.append(
            {
                "entity_key": key,
                "event_type": "sprint_changed",
                "field": "sprint_id",
                "old_value": None,
                "new_value": sprint_id,
                "actor": "sofia",
                "occurred_at": clock.at(created_day),
            }
        )

    original_assignee = spec.get("original_assignee")
    first_estimate = spec.get("initial_estimate", spec["estimate"])

    def emit_changes():
        # Hand-picked mid-flight changes (re-estimates, due-date slips),
        # emitted in date order at the point in the story's life they fall.
        for change in spec.get("changes", []):
            events.append(
                {
                    "entity_key": key,
                    "event_type": change["event_type"],
                    "field": change["field"],
                    "old_value": change["old"],
                    "new_value": change["new"],
                    "actor": change["actor"],
                    "occurred_at": clock.at(reference + timedelta(days=change["offset"])),
                }
            )

    if first_estimate is not None:
        events.append(
            {
                "entity_key": key,
                "event_type": "estimate_changed",
                "field": "estimate_days",
                "old_value": None,
                "new_value": str(first_estimate),
                "actor": actor_for_work,
                "occurred_at": clock.at(
                    created_day  # hand-dated stories are sized when filed
                    if "created" in dates
                    else min(
                        created_day + timedelta(days=rng.randint(0, 2)),
                        reference - timedelta(days=1),
                    )
                ),
            }
        )

    started_at = None
    completed_at = None
    status = spec["status"]

    if status == "backlog":
        emit_changes()
    else:
        if "started" in dates:
            started_day = dates["started"]
        elif "stale" in flags:
            # Seeded imperfection: started weeks ago, no activity since.
            started_day = reference - timedelta(days=25)
        else:
            started_day = s_start + timedelta(days=rng.randint(0, 2))
        if blocker_done:
            started_day = max(started_day, max(blocker_done) + timedelta(days=1))
        started_day = _next_weekday(started_day)
        started_at = clock.at(started_day)
        events.append(
            {
                "entity_key": key,
                "event_type": "status_changed",
                "field": "status",
                "old_value": "backlog",
                "new_value": "in_progress",
                "actor": actor_for_work,
                "occurred_at": started_at,
            }
        )

        if original_assignee:
            events.append(
                {
                    "entity_key": key,
                    "event_type": "assignee_changed",
                    "field": "assignee",
                    "old_value": original_assignee,
                    "new_value": spec["assignee"],
                    "actor": "sofia",
                    "occurred_at": clock.at(started_day + timedelta(days=2)),
                }
            )
        emit_changes()

        if status == "done":
            if "done" in dates:
                completed_day = dates["done"]
                review_day = dates["review"]
            else:
                effort = spec["estimate"] if spec["estimate"] is not None else 3
                span = max(1, round(effort * rng.uniform(0.8, 1.3)))
                completed_day = started_day + timedelta(days=span)
                latest = min(s_end, reference - timedelta(days=1))
                if completed_day > latest:
                    completed_day = latest
                completed_day = max(completed_day, started_day + timedelta(days=1))
                review_day = max(
                    started_day + timedelta(days=1), completed_day - timedelta(days=1)
                )
            events.append(
                {
                    "entity_key": key,
                    "event_type": "status_changed",
                    "field": "status",
                    "old_value": "in_progress",
                    "new_value": "in_review",
                    "actor": actor_for_work,
                    "occurred_at": clock.at(review_day),
                }
            )
            completed_at = clock.at(completed_day)
            events.append(
                {
                    "entity_key": key,
                    "event_type": "status_changed",
                    "field": "status",
                    "old_value": "in_review",
                    "new_value": "done",
                    "actor": actor_for_work,
                    "occurred_at": completed_at,
                }
            )
        elif "stale" in flags and sprint_off is not None:
            # Carried over at each sprint close since it started; the moves
            # are sprint-close bookkeeping, not work on the story.
            started_idx = _sprint_index(started_day)
            for idx in range(started_idx + 1, sprint_idx + 1):
                rollover = SPRINT_ANCHOR + timedelta(days=idx * SPRINT_DAYS)
                events.append(
                    {
                        "entity_key": key,
                        "event_type": "sprint_changed",
                        "field": "sprint_id",
                        "old_value": f"sprint-{idx - 1}",
                        "new_value": f"sprint-{idx}",
                        "actor": "sofia",
                        "occurred_at": clock.at(rollover),
                    }
                )
        elif status == "in_review" and "returned" in dates:
            # Review rework: sent back once by the reviewer, then resubmitted.
            for day, old, new, actor in (
                (dates["review"], "in_progress", "in_review", actor_for_work),
                (dates["returned"], "in_review", "in_progress", spec["reviewer"]),
                (dates["rereview"], "in_progress", "in_review", actor_for_work),
            ):
                events.append(
                    {
                        "entity_key": key,
                        "event_type": "status_changed",
                        "field": "status",
                        "old_value": old,
                        "new_value": new,
                        "actor": actor,
                        "occurred_at": clock.at(day),
                    }
                )
        elif status == "in_review":
            review_day = min(started_day + timedelta(days=rng.randint(3, 5)), reference - timedelta(days=1))
            events.append(
                {
                    "entity_key": key,
                    "event_type": "status_changed",
                    "field": "status",
                    "old_value": "in_progress",
                    "new_value": "in_review",
                    "actor": actor_for_work,
                    "occurred_at": clock.at(review_day),
                }
            )
        elif status == "blocked":
            blocked_day = min(started_day + timedelta(days=rng.randint(1, 3)), reference - timedelta(days=1))
            events.append(
                {
                    "entity_key": key,
                    "event_type": "status_changed",
                    "field": "status",
                    "old_value": "in_progress",
                    "new_value": "blocked",
                    "actor": actor_for_work,
                    "occurred_at": clock.at(blocked_day),
                }
            )

    if "overdue" in flags:
        # Seeded imperfection: the due date slipped once and is still in the past.
        first_due = (reference - timedelta(days=11)).isoformat()
        # The slipped date lands mid-week, clear of the Thanksgiving holiday.
        due_date = (reference - timedelta(days=6)).isoformat()
        events.append(
            {
                "entity_key": key,
                "event_type": "due_date_changed",
                "field": "due_date",
                "old_value": first_due,
                "new_value": due_date,
                "actor": actor_for_work,
                "occurred_at": clock.at(reference - timedelta(days=8)),
            }
        )

    return {
        "key": key,
        "title": spec["title"],
        "description": spec["description"],
        "epic_key": spec["epic"],
        "assignee": spec["assignee"],
        "status": status,
        "estimate_days": spec["estimate"],
        "priority": spec["priority"],
        "labels": list(spec["labels"]),
        "sprint_id": sprint_id,
        "created_at": created_at,
        "started_at": started_at,
        "completed_at": completed_at,
        "due_date": due_date,
    }


def generate_program(seed=DEFAULT_SEED, reference_date=DEFAULT_REFERENCE_DATE):
    """Build the full fixture set as a plain dict. Pure and deterministic."""
    reference = date.fromisoformat(reference_date)
    rng = Random(seed)

    team = [dict(m) for m in TEAM]

    sprints = []
    current_sprint_id = f"sprint-{_sprint_index(reference)}"
    for offset in SPRINT_OFFSETS:
        idx, start, end = _sprint_window(reference, offset)
        capacity = {}
        for member in TEAM:
            fixed = FIXED_CAPACITY.get(member["role"])
            capacity[member["id"]] = (
                fixed if fixed is not None else rng.choice(ENGINEER_CAPACITY_CHOICES)
            )
        sprints.append(
            {
                "id": f"sprint-{idx}",
                "name": f"Sprint {idx}",
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "capacity": capacity,
            }
        )

    owners = {e["key"]: e["owner"] for e in EPICS}
    events = []
    stories = []
    completed = {}  # story key -> completion date, for blocker-aware starts
    for index, spec in enumerate(STORIES):
        key = _story_key(index)
        blocker_done = [
            completed[b] for b, t in DEPENDENCY_EDGES if t == key and b in completed
        ]
        story = _generate_story(
            index, spec, reference, rng, events, owners[spec["epic"]], blocker_done
        )
        if story["completed_at"]:
            completed[key] = date.fromisoformat(story["completed_at"][:10])
        stories.append(story)

    # Epic status derives from its stories' states.
    epics = []
    for spec in EPICS:
        statuses = [s["status"] for s in stories if s["epic_key"] == spec["key"]]
        if statuses and all(s == "done" for s in statuses):
            status = "done"
        elif any(s != "backlog" for s in statuses):
            status = "in_progress"
        else:
            status = "not_started"
        epics.append(
            {
                "key": spec["key"],
                "name": spec["name"],
                "goal": spec["goal"],
                "status": status,
                "owner": spec["owner"],
                "target_date": (reference + timedelta(days=spec["target_offset"])).isoformat(),
            }
        )

    milestones = [
        {
            "id": m["id"],
            "name": m["name"],
            "target_date": (reference + timedelta(days=m["target_offset"])).isoformat(),
            "epic_keys": list(m["epic_keys"]),
        }
        for m in MILESTONES
    ]

    dependencies = [
        {"blocker_key": edge[0], "blocked_key": edge[1]} for edge in DEPENDENCY_EDGES
    ]

    events.sort(key=lambda e: (e["occurred_at"], e["entity_key"], e["event_type"]))
    history = [{"id": i + 1, **e} for i, e in enumerate(events)]

    return {
        "meta": {
            "program": PROGRAM_NAME,
            "project_key": PROJECT_KEY,
            "seed": seed,
            "reference_date": reference_date,
            "current_sprint_id": current_sprint_id,
            "schema_version": 1,
        },
        "team": team,
        "sprints": sprints,
        "epics": epics,
        "stories": stories,
        "dependencies": dependencies,
        "milestones": milestones,
        "history": history,
    }


def canonical_json(fixture):
    """Canonical byte form of a fixture: the determinism contract is that the
    same (seed, reference_date) always reproduces this string exactly.

    Numeric values are ints, never integral floats: a Workers RPC hop turns
    3.0 into a JS number and back into 3, which would change these bytes.
    Keeping the fixture int-only makes the digest stable across the
    Worker -> Durable Object boundary (verified by the seeded meta row)."""
    return json.dumps(fixture, sort_keys=True, separators=(",", ":"))


def fixture_digest(fixture):
    return hashlib.sha256(canonical_json(fixture).encode("utf-8")).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Emit program fixtures as canonical JSON")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--reference-date", default=DEFAULT_REFERENCE_DATE)
    parser.add_argument(
        "--digest", action="store_true", help="print the SHA-256 digest instead of JSON"
    )
    args = parser.parse_args(argv)
    fixture = generate_program(seed=args.seed, reference_date=args.reference_date)
    print(fixture_digest(fixture) if args.digest else canonical_json(fixture))


if __name__ == "__main__":
    main()
